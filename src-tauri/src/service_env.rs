//! What the local service is started with on Windows. Nothing of the environment this app was
//! started with is handed on: the names below, at the values Windows itself holds for the
//! account, and what this app adds. The Mac app does the same
//! (native/mac/ServiceEnvironment.swift).

use std::ffi::OsString;

/// The names handed on, however they are capitalised.
pub const KEPT: &[&str] = &[
    // Windows itself, and where programs and what they share are.
    "SystemRoot",
    "SystemDrive",
    "windir",
    "ComSpec",
    "PATHEXT",
    "OS",
    "DriverData",
    "ProgramData",
    "ALLUSERSPROFILE",
    "ProgramFiles",
    "ProgramFiles(x86)",
    "ProgramW6432",
    "CommonProgramFiles",
    "CommonProgramFiles(x86)",
    "CommonProgramW6432",
    // The account and its folders.
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "PUBLIC",
    "TEMP",
    "TMP",
    "USERNAME",
    "USERDOMAIN",
    "COMPUTERNAME",
    // The processor, by which the libraries that do the arithmetic choose.
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_IDENTIFIER",
    "PROCESSOR_LEVEL",
    "PROCESSOR_REVISION",
];

/// Of `system`, what is kept, with a plain PATH: the service's own folder and Windows'.
pub fn service_environment(system: Vec<(OsString, OsString)>, own: Option<OsString>) -> Vec<(OsString, OsString)> {
    let named = |name: &OsString, wanted: &str| name.to_str().is_some_and(|name| name.eq_ignore_ascii_case(wanted));
    let mut kept: Vec<(OsString, OsString)> = system
        .into_iter()
        .filter(|(name, _)| KEPT.iter().any(|wanted| named(name, wanted)))
        .collect();
    let mut path = own.unwrap_or_default();
    if let Some((_, root)) = kept.iter().find(|(name, _)| named(name, "SystemRoot")) {
        for folder in ["\\System32", "", "\\System32\\Wbem"] {
            if !path.is_empty() {
                path.push(";");
            }
            path.push(root);
            path.push(folder);
        }
    }
    kept.push((OsString::from("PATH"), path));
    kept
}

/// The environment Windows makes for this account from what is kept in the system, taking
/// nothing from this process.
#[cfg(windows)]
pub fn system_environment() -> std::io::Result<Vec<(OsString, OsString)>> {
    use std::ffi::c_void;
    use std::os::windows::ffi::OsStringExt;

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetCurrentProcess() -> *mut c_void;
        fn CloseHandle(handle: *mut c_void) -> i32;
    }
    #[link(name = "advapi32")]
    unsafe extern "system" {
        fn OpenProcessToken(process: *mut c_void, access: u32, token: *mut *mut c_void) -> i32;
    }
    #[link(name = "userenv")]
    unsafe extern "system" {
        fn CreateEnvironmentBlock(block: *mut *mut u16, token: *mut c_void, inherit: i32) -> i32;
        fn DestroyEnvironmentBlock(block: *mut u16) -> i32;
    }
    const TOKEN_DUPLICATE: u32 = 0x0002;
    const TOKEN_QUERY: u32 = 0x0008;

    let mut token = std::ptr::null_mut();
    if unsafe { OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY | TOKEN_DUPLICATE, &mut token) } == 0 {
        return Err(std::io::Error::last_os_error());
    }
    let mut block: *mut u16 = std::ptr::null_mut();
    let made = unsafe { CreateEnvironmentBlock(&mut block, token, 0) };
    let failed = std::io::Error::last_os_error();
    unsafe { CloseHandle(token) };
    if made == 0 {
        return Err(failed);
    }
    // "NAME=value" one after another, each ended by a zero, and one more zero at the end.
    let mut entries = Vec::new();
    unsafe {
        let mut at = block;
        while *at != 0 {
            let mut length = 0;
            while *at.add(length) != 0 {
                length += 1;
            }
            let entry = std::slice::from_raw_parts(at, length);
            // The separator is looked for after the first character: a drive's own folder is
            // listed under a name that begins with one.
            if let Some(split) = entry.iter().skip(1).position(|&unit| unit == u16::from(b'=')) {
                let split = split + 1;
                entries.push((OsString::from_wide(&entry[..split]), OsString::from_wide(&entry[split + 1..])));
            }
            at = at.add(length + 1);
        }
        DestroyEnvironmentBlock(block);
    }
    Ok(entries)
}

/// Leaves `command` with that environment alone. What this app adds is set after it.
#[cfg(windows)]
pub fn apply(command: &mut std::process::Command, own: Option<OsString>) -> std::io::Result<()> {
    let environment = service_environment(system_environment()?, own);
    command.env_clear();
    command.envs(environment);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::service_environment;
    use std::ffi::OsString;

    fn entry(name: &str, value: &str) -> (OsString, OsString) {
        (name.into(), value.into())
    }

    #[test]
    fn only_the_named_are_handed_on() {
        let system = vec![
            entry("SystemRoot", "C:\\Windows"),
            entry("UserProfile", "C:\\Users\\a"),
            entry("Path", "C:\\somewhere"),
            entry("PYTHONPATH", "x"),
            entry("PYTHONHOME", "x"),
            entry("MC_DATA_DIR", "x"),
            entry("DEBAN_PYTHON", "x"),
            entry("HTTPS_PROXY", "x"),
        ];
        let environment = service_environment(system, Some("C:\\app\\python".into()));
        let names: Vec<_> = environment.iter().map(|(name, _)| name.to_str().unwrap()).collect();
        assert_eq!(names, ["SystemRoot", "UserProfile", "PATH"]);
        assert_eq!(
            environment[2].1,
            OsString::from("C:\\app\\python;C:\\Windows\\System32;C:\\Windows;C:\\Windows\\System32\\Wbem")
        );
    }

    /// A real program, started the way the service is, with names planted in this process.
    #[cfg(windows)]
    #[test]
    fn a_program_started_this_way_gets_nothing_from_outside() {
        use std::io::Read;
        use std::process::{Command, Stdio};
        use std::time::{Duration, Instant};

        let shell = format!("{}\\System32\\cmd.exe", std::env::var("SystemRoot").expect("SystemRoot"));
        // The last three are names that are kept: the system's values are used, not these.
        for name in [
            "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "MC_DATA_DIR", "MC_PORT", "DEBAN_PYTHON",
            "DEBAN_APPROOT", "XDG_DATA_HOME", "HF_HOME", "LOCALAPPDATA", "APPDATA", "USERPROFILE",
        ] {
            std::env::set_var(name, "planted-marker");
        }
        let mut command = Command::new(shell);
        super::apply(&mut command, None).expect("the account's environment");
        let mut child = command
            .args(["/d", "/c", "set"])
            .stdout(Stdio::piped())
            .spawn()
            .expect("start");
        let began = Instant::now();
        while child.try_wait().expect("wait").is_none() {
            if began.elapsed() > Duration::from_secs(30) {
                let _ = child.kill();
                panic!("did not end");
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        let mut said = Vec::new();
        child.stdout.take().expect("output").read_to_end(&mut said).expect("read");
        let said = String::from_utf8_lossy(&said).to_ascii_uppercase();
        assert!(!said.contains("PLANTED-MARKER"), "{said}");
        for name in [
            "SYSTEMROOT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "PROGRAMDATA",
            "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PATH",
        ] {
            assert!(said.lines().any(|line| line.starts_with(&format!("{name}="))), "{name} is missing");
        }
    }
}
