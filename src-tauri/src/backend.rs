//! Spawn / supervise the embedded (or dev) Python FastAPI backend.
//! Mirrors packaging/launcher/main.swift Backend.

use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::quit::{parse_busy, Busy};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

pub struct BackendPaths {
    pub python: PathBuf,
    pub app_root: PathBuf,
    pub log_path: PathBuf,
}

/// Resolve python + approot for production (bundled resources) or development (repo .venv).
/// A release build runs what it carries and nothing else: neither variables nor the folder
/// it was started in name another.
pub fn resolve_paths(resource_dir: &Path, repo_hint: Option<&Path>) -> Result<BackendPaths, String> {
    let log_path = log_file_path()?;

    // Explicit overrides for debugging.
    #[cfg(debug_assertions)]
    if let (Ok(py), Ok(root)) = (std::env::var("DEBAN_PYTHON"), std::env::var("DEBAN_APPROOT")) {
        return Ok(BackendPaths {
            python: PathBuf::from(py),
            app_root: PathBuf::from(root),
            log_path,
        });
    }

    // Bundled layout (prepared by packaging/build_windows.ps1):
    //   <resource_dir>/backend/python/deban.exe          (preferred; Privacy UX)
    //   <resource_dir>/backend/python/deban-backend.exe  (legacy rename)
    //   <resource_dir>/backend/python/python.exe         (mid-build stock CPython)
    //   <resource_dir>/backend/approot/{main.py,app/,ui/}
    let bundled_root = resource_dir.join("backend/approot");
    // Release payloads compile Deban's Python entry point to `main.pyc` and
    // remove the source file. Development payloads retain `main.py`.
    let has_entry = bundled_root.join("main.py").is_file() || bundled_root.join("main.pyc").is_file();
    let bundled_py = [
        resource_dir.join("backend/python/deban.exe"),
        resource_dir.join("backend/python/deban-backend.exe"),
        resource_dir.join("backend/python/python.exe"),
    ]
    .into_iter()
    .find(|p| p.is_file());
    if let Some(bundled_py) = bundled_py {
        if has_entry {
            return Ok(BackendPaths {
                python: bundled_py,
                app_root: bundled_root,
                log_path,
            });
        }
    }

    // Dev layout: repo root with .venv + main.py
    #[cfg(debug_assertions)]
    if let Some((python, app_root)) = checkout(repo_hint) {
        return Ok(BackendPaths {
            python,
            app_root,
            log_path,
        });
    }
    #[cfg(not(debug_assertions))]
    let _ = repo_hint;

    Err(format!(
        "backend not found.\n\
         Expected bundled resources under:\n  {}",
        resource_dir.join("backend").display()
    ))
}

/// A checkout to run from, for a debug build.
#[cfg(debug_assertions)]
fn checkout(repo_hint: Option<&Path>) -> Option<(PathBuf, PathBuf)> {
    let mut candidates = Vec::new();
    if let Some(h) = repo_hint {
        candidates.push(h.to_path_buf());
    }
    if let Ok(cwd) = std::env::current_dir() {
        candidates.push(cwd.clone());
        candidates.push(cwd.join(".."));
    }
    // cargo run from src-tauri/
    candidates.push(PathBuf::from(".."));
    candidates.push(PathBuf::from("../.."));
    candidates.into_iter().find_map(|root| {
        let root = root.canonicalize().unwrap_or(root);
        let py = root.join(".venv/Scripts/python.exe");
        (py.is_file() && root.join("main.py").is_file()).then_some((py, root))
    })
}

/// A folder of this account's, as Windows has it, not as this app was started with it.
#[cfg(windows)]
fn account_folder(name: &str) -> Option<PathBuf> {
    crate::service_env::system_environment()
        .ok()?
        .into_iter()
        .find(|(entry, _)| entry.to_str().is_some_and(|entry| entry.eq_ignore_ascii_case(name)))
        .map(|(_, value)| PathBuf::from(value))
}

#[cfg(not(windows))]
fn account_folder(name: &str) -> Option<PathBuf> {
    std::env::var_os(name).map(PathBuf::from)
}

fn log_file_path() -> Result<PathBuf, String> {
    let base = account_folder("LOCALAPPDATA")
        .or_else(|| account_folder("APPDATA"))
        .ok_or_else(|| "LOCALAPPDATA / APPDATA not set".to_string())?;
    // The folder the launcher already uses. %LOCALAPPDATA%\Deban belongs to the
    // Deban released before November 2026, which keeps meetings there.
    let dir = base.join("Deban-Desktop").join("logs");
    fs::create_dir_all(&dir).map_err(|e| format!("create log dir: {e}"))?;
    Ok(dir.join("backend.log"))
}

pub fn pick_port() -> Result<u16, String> {
    // Reserve an ephemeral loopback port through the OS rather than assuming a
    // popular fixed port such as 8765 is free. The Windows named mutex in
    // lib.rs remains the single-instance authority; this only isolates Deban
    // from unrelated local applications.
    let listener = TcpListener::bind("127.0.0.1:0")
        .map_err(|e| format!("reserve loopback port: {e}"))?;
    let port = listener
        .local_addr()
        .map_err(|e| format!("read reserved loopback port: {e}"))?
        .port();
    drop(listener);
    Ok(port)
}

/// 256 bits from the operating system, as text.
fn random_secret() -> Result<String, String> {
    let mut bytes = [0u8; 32];
    fill_random(&mut bytes)?;
    Ok(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
}

#[cfg(windows)]
fn fill_random(bytes: &mut [u8]) -> Result<(), String> {
    #[link(name = "bcrypt")]
    unsafe extern "system" {
        fn BCryptGenRandom(algorithm: *mut std::ffi::c_void, buffer: *mut u8, length: u32, flags: u32) -> i32;
    }
    const USE_SYSTEM_PREFERRED_RNG: u32 = 2;
    let status = unsafe {
        BCryptGenRandom(std::ptr::null_mut(), bytes.as_mut_ptr(), bytes.len() as u32, USE_SYSTEM_PREFERRED_RNG)
    };
    if status == 0 { Ok(()) } else { Err(format!("random generator failed ({status:#x})")) }
}

#[cfg(not(windows))]
fn fill_random(bytes: &mut [u8]) -> Result<(), String> {
    fs::File::open("/dev/urandom")
        .and_then(|mut source| source.read_exact(bytes))
        .map_err(|e| format!("random generator failed: {e}"))
}

/// Whether a health check reply comes from the service this shell started:
/// another program that took the port cannot know the instance value.
fn is_ours(response: &str, instance: &str) -> bool {
    let mut lines = response.split("\r\n");
    let healthy = lines
        .next()
        .is_some_and(|line| line.starts_with("HTTP/1.") && line.contains(" 204"));
    healthy
        && lines.take_while(|line| !line.is_empty()).any(|line| {
            line.split_once(':').is_some_and(|(name, value)| {
                name.eq_ignore_ascii_case("x-deban-instance") && value.trim() == instance
            })
        })
}

pub fn status_ok(port: u16, instance: &str) -> bool {
    let addr = match format!("127.0.0.1:{port}").to_socket_addrs() {
        Ok(mut a) => match a.next() {
            Some(x) => x,
            None => return false,
        },
        Err(_) => return false,
    };
    let mut stream = match TcpStream::connect_timeout(&addr, Duration::from_millis(400)) {
        Ok(s) => s,
        Err(_) => return false,
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(800)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(400)));
    let request = format!(
        "GET /health HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut response = Vec::new();
    let mut buf = [0u8; 512];
    while response.len() < 4096 && !response.windows(4).any(|window| window == b"\r\n\r\n") {
        match stream.read(&mut buf) {
            Ok(0) | Err(_) => break,
            Ok(n) => response.extend_from_slice(&buf[..n]),
        }
    }
    is_ours(&String::from_utf8_lossy(&response), instance)
}

/// None if the service did not answer as it should, which is not "nothing left".
pub fn still_busy(port: u16, key: &str) -> Option<Busy> {
    let address = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(400)).ok()?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let request = format!(
        "GET /api/shell/status HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Deban-Shell {key}\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(request.as_bytes()).ok()?;
    let mut answer = String::new();
    let _ = stream.read_to_string(&mut answer);
    parse_busy(&answer)
}

pub struct Backend {
    child: Child,
    pub port: u16,
    pub log_path: PathBuf,
    // Sent to the service down a pipe: the first lets this window in once, the
    // second shows that what answers on the port is the service started here.
    open_code: String,
    instance: String,
    // The third line: reads only what decides whether to ask before quitting.
    status_key: String,
}

impl Backend {
    pub fn start(paths: &BackendPaths) -> Result<Self, String> {
        let port = pick_port()?;
        let open_code = random_secret()?;
        let instance = random_secret()?;
        let status_key = random_secret()?;
        if let Some(parent) = paths.log_path.parent() {
            fs::create_dir_all(parent).ok();
        }
        let mut log = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&paths.log_path)
            .map_err(|e| format!("open log {}: {e}", paths.log_path.display()))?;
        let stamp = chrono_like_stamp();
        writeln!(log, "\n===== launch {stamp} port {port} =====").ok();

        let log_out = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&paths.log_path)
            .map_err(|e| format!("open log for stdout: {e}"))?;
        let log_err = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&paths.log_path)
            .map_err(|e| format!("open log for stderr: {e}"))?;

        // Windows release builds ship Deban's backend as bytecode rather than
        // readable .py files.  Keep the source entrypoint for `-Dev` runs.
        let entrypoint = if paths.app_root.join("main.pyc").is_file() { "main.pyc" } else { "main.py" };
        let mut cmd = Command::new(&paths.python);
        // The service's environment is made here, not inherited: see service_env.rs. The
        // embedded python's own folder comes first on its PATH.
        #[cfg(windows)]
        crate::service_env::apply(&mut cmd, paths.python.parent().map(|bin| bin.as_os_str().to_owned()))
            .map_err(|e| format!("environment of the local service: {e}"))?;
        cmd.arg("-u")
            .arg(entrypoint)
            .current_dir(&paths.app_root)
            .env("MC_PORT", port.to_string())
            .env("MC_DESKTOP_NATIVE_AUDIO", "1")
            .env("MC_LAUNCHER", "windows-tauri")
            .env("PYTHONNOUSERSITE", "1")
            .env("PYTHONUNBUFFERED", "1")
            .env("PYTHONDONTWRITEBYTECODE", "1")
            // Three lines go down this pipe at once; it then stays open. The backend is
            // told to quit over it, and sees it close if this app goes.
            .env("MC_OPEN_CODE_STDIN", "1")
            .env("MC_PARENT_PIPE", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::from(log_out))
            .stderr(Stdio::from(log_err));

        // Python is a console-subsystem executable. Keep the desktop shell
        // window-only while its output continues to be captured in backend.log.
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("spawn {}: {e}", paths.python.display()))?;
        // Not on the command line, not in a file. The pipe stays open: see stop().
        let sent = match child.stdin.as_mut() {
            Some(input) => input.write_all(format!("{open_code}\n{instance}\n{status_key}\n").as_bytes()),
            None => Err(std::io::ErrorKind::BrokenPipe.into()),
        };
        if let Err(e) = sent {
            let _ = child.kill();
            let _ = child.wait();
            return Err(format!("start the local service: {e}"));
        }

        Ok(Backend {
            child,
            port,
            log_path: paths.log_path.clone(),
            open_code,
            instance,
            status_key,
        })
    }

    pub fn status_key(&self) -> String {
        self.status_key.clone()
    }

    /// The address the window loads once: it exchanges the code for access.
    pub fn window_url(&self) -> String {
        format!("http://127.0.0.1:{}/open?code={}", self.port, self.open_code)
    }

    pub fn wait_ready(&mut self, timeout: Duration) -> Result<(), String> {
        wait_until_ready(self.port, &self.instance, timeout, &mut self.child)
    }

    /// "quit": write everything and exit. "now": do not wait for what is not yet
    /// written down. The pipe stays open, so the one can follow the other.
    pub fn say(&mut self, word: &str) {
        if let Some(pipe) = self.child.stdin.as_mut() {
            let _ = pipe.write_all(format!("{word}\n").as_bytes());
        }
    }

    pub fn running(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None))
    }

    /// Stops waiting. The service sees the pipe close and finishes alone.
    pub fn leave(&mut self) {
        self.child.stdin.take();
    }

    /// Asks the backend to write what it holds only in memory and exit, and waits
    /// for it. It is never killed: if this app stops waiting, it finishes alone.
    pub fn stop(&mut self) {
        let Some(mut pipe) = self.child.stdin.take() else { return };  // asked already
        let _ = pipe.write_all(b"quit\n");
        drop(pipe);
        let asked = Instant::now();
        while matches!(self.child.try_wait(), Ok(None)) && asked.elapsed() < Duration::from_secs(300) {
            std::thread::sleep(Duration::from_millis(100));
        }
    }
}

impl Drop for Backend {
    fn drop(&mut self) {
        self.stop();
    }
}

pub type SharedBackend = Arc<Mutex<Option<Backend>>>;

pub fn wait_until_ready(port: u16, instance: &str, timeout: Duration, child: &mut Child) -> Result<(), String> {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if let Ok(Some(status)) = child.try_wait() {
            return Err(format!(
                "backend exited before ready (code {:?})",
                status.code()
            ));
        }
        if status_ok(port, instance) {
            return Ok(());
        }
        std::thread::sleep(Duration::from_millis(400));
    }
    Err(format!(
        "backend did not become ready within {}s",
        timeout.as_secs()
    ))
}

fn chrono_like_stamp() -> String {
    // Avoid pulling chrono just for a log banner; local time via Windows-friendly ISO-ish stamp.
    use std::time::SystemTime;
    match SystemTime::now().duration_since(SystemTime::UNIX_EPOCH) {
        Ok(d) => format!("unix={}", d.as_secs()),
        Err(_) => "unix=?".into(),
    }
}

#[cfg(test)]
mod tests {
    use super::{is_ours, pick_port, random_secret};
    use std::net::TcpListener;

    #[test]
    fn secrets_are_256_bits_and_differ() {
        let first = random_secret().expect("random");
        assert_eq!(first.len(), 64);
        assert!(first.chars().all(|c| c.is_ascii_hexdigit()));
        assert_ne!(first, random_secret().expect("random"));
    }

    #[test]
    fn only_the_service_this_shell_started_counts_as_ready() {
        let reply = "HTTP/1.1 204 No Content\r\ndate: now\r\nx-deban-instance: abc\r\n\r\n";
        assert!(is_ours(reply, "abc"));
        assert!(!is_ours(reply, "abd"));
        assert!(!is_ours("HTTP/1.1 204 No Content\r\n\r\n", "abc"));
        assert!(!is_ours("HTTP/1.1 200 OK\r\nx-deban-instance: abc\r\n\r\n", "abc"));
        assert!(!is_ours("HTTP/1.1 204 No Content\r\n\r\nx-deban-instance: abc", "abc"));
    }

    #[test]
    fn picks_a_bindable_ephemeral_loopback_port() {
        let port = pick_port().expect("reserve loopback port");
        assert_ne!(port, 0);
        TcpListener::bind(("127.0.0.1", port)).expect("selected port remains bindable");
    }
}
