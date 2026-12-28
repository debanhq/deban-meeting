import Darwin
import Foundation

/// What the service is started with. Nothing of the environment this app was given is handed
/// on as it came: the account's folders as the system has them, a plain PATH, and what the app
/// itself adds.
enum ServiceEnvironment {
    static func base(inherited: [String: String] = ProcessInfo.processInfo.environment) -> [String: String] {
        var env = ["PATH": "/usr/bin:/bin:/usr/sbin:/sbin"]
        if let account = getpwuid(getuid()) {
            env["HOME"] = String(cString: account.pointee.pw_dir)
            env["USER"] = String(cString: account.pointee.pw_name)
            env["LOGNAME"] = env["USER"]
            env["SHELL"] = String(cString: account.pointee.pw_shell)
        }
        var folder = [CChar](repeating: 0, count: Int(PATH_MAX))
        if confstr(_CS_DARWIN_USER_TEMP_DIR, &folder, folder.count) > 0 { env["TMPDIR"] = String(cString: folder) }
        // The language, where it is the name of one: it chooses words and can do nothing else.
        for name in ["LANG", "LC_ALL", "LC_CTYPE"] {
            if let value = inherited[name],
               value.range(of: #"^[A-Za-z]{1,8}([_-][A-Za-z0-9]{1,8})*(\.[A-Za-z0-9-]{1,16})?$"#, options: .regularExpression) != nil {
                env[name] = value
            }
        }
        #if BLIND_TEST
        // The blind test's window finds its data by this too (blindtest/Blind.swift).
        if let moved = inherited["XDG_DATA_HOME"] { env["XDG_DATA_HOME"] = moved }
        #endif
        return env
    }
}
