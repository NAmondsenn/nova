// Nova.app's executable, Contents/MacOS/Nova, which install.sh builds on the Mac with
// `swiftc -O -swift-version 5`. It runs the venv's Python inside this very process, so macOS
// names the process Nova (Activity Monitor, the microphone indicator and its prompt) and keys
// the microphone and Accessibility grants to Nova.app, rather than to Python. install.sh signs
// it with Nova's own certificate, so those grants outlast a rebuild (decision 0043), once
// they have been given to a build signed with it.
//
// It finds the base Python from the venv's pyvenv.cfg ("home = <base>/bin"), loads the
// framework's library beside that folder (<base>/Python), sets PYTHONEXECUTABLE to the
// venv's python3, so sys.executable and sys.prefix are the venv's, and hands its arguments
// to Py_BytesMain, exiting with what that returns. Given no arguments, or only the -psn_ one
// an older macOS adds when an app is opened, Nova.app is being opened by hand, so it runs the
// launcher with --open. If Python can't be loaded it runs the venv's python3 instead, with
// the same arguments, first writing one line to standard error saying why (for the
// satellite, the launcher copies that into its log of what the satellite writes there):
// macOS then names the process Python, but Nova still runs. If python3 can't be run either,
// the Python Nova was installed with has gone: started by the launcher, it exits with 127,
// which the launcher tells the user of; opened by hand or started at login, to be the
// launcher, nobody reads standard error and there is no launcher yet to say anything, so it
// adds a line to the launcher's log and tells the user in one alert of macOS's own. Kept as
// close as it can be to the draft Task 0 proved on the Mac.
import Foundation

let app = NSHomeDirectory() + "/Library/Application Support/Nova/app"
let venv = NSHomeDirectory() + "/Library/Application Support/Nova/app/venv"
let python3 = venv + "/bin/python3"
// The launcher's log, which this adds a line to when it can't start to be the launcher.
let launcherLog = NSHomeDirectory() + "/Library/Application Support/Nova/data/logs/launcher.log"

// The arguments to run Python with: as given, or the launcher's --open when Nova.app is opened.
func pythonArguments(_ given: [String]) -> [String] {
    if given.count == 1 || (given.count == 2 && given[1].hasPrefix("-psn_")) {
        return [given[0], app + "/scripts/mac/launcher.py", "--open"]
    }
    return given
}

// Whether the launcher started this: it gives a pipe for standard error, which it copies to
// a log and tells the user from. Opened by hand, or started by launchd at login, there is none.
func launcherIsReading() -> Bool {
    var info = stat()
    if fstat(FileHandle.standardError.fileDescriptor, &info) != 0 {
        return false
    }
    // Each number is made an Int32 before they meet, whichever integer type the system gives
    // the file's kind and the two it is held against: none is ever more than sixteen bits.
    return (Int32(info.st_mode) & Int32(S_IFMT)) == Int32(S_IFIFO)
}

// Adds a line to the launcher's own log, in the launcher's form: the time, the level, the words.
func addToLaunchersLog(_ words: String) {
    let stamp = DateFormatter()
    stamp.locale = Locale(identifier: "en_US_POSIX")
    stamp.dateFormat = "yyyy-MM-dd HH:mm:ss,SSS"
    let line = stamp.string(from: Date()) + " ERROR " + words + "\n"
    let logs = (launcherLog as NSString).deletingLastPathComponent
    try? FileManager.default.createDirectory(atPath: logs, withIntermediateDirectories: true, attributes: nil)
    if !FileManager.default.fileExists(atPath: launcherLog) {
        FileManager.default.createFile(atPath: launcherLog, contents: nil, attributes: nil)
    }
    if let log = FileHandle(forWritingAtPath: launcherLog) {
        log.seekToEndOfFile()
        log.write(line.data(using: .utf8)!)
        log.closeFile()
    }
}

// Tells the user in an alert of macOS's own, which needs no permission as a notification
// would, and waits for OK. Returns whether macOS showed it.
func alertTheUser(_ words: String) -> Bool {
    // A caution (kCFUserNotificationCautionAlertLevel), by its number as the launcher has it
    // too; no time limit; and nothing named but the heading and the words, so OK alone.
    let caution: CFOptionFlags = 2
    var answer: CFOptionFlags = 0
    let failed = CFUserNotificationDisplayAlert(0, caution, nil, nil, nil,
                                                "Nova can't start" as CFString, words as CFString,
                                                nil, nil, nil, &answer)
    return failed == 0
}

func fallback(_ arguments: [String], _ why: String) -> Never {
    // Unbuffered, as execv replaces the process and would lose print's buffer.
    let line = "Nova couldn't load Python (\(why)), so the venv's python3 runs it instead\n"
    FileHandle.standardError.write(line.data(using: .utf8)!)
    var args = arguments
    args[0] = python3
    let cargs = args.map { strdup($0) } + [nil]
    execv(python3, cargs)
    // Only reached when python3 couldn't be run either.
    let reason = String(cString: strerror(errno))
    perror("execv")
    if launcherIsReading() {
        exit(127)
    }
    addToLaunchersLog("Nova couldn't load Python (\(why)) or run \(python3) (\(reason)), so it can't start")
    // Once the user has been told, it ends as a success: launchd starts it again after any
    // other exit, every ten seconds, and each start would raise the alert again.
    let words = "The Python it was installed with has gone. Install Nova again." + "\n\n" +
        "The detail is in " + launcherLog
    exit(alertTheUser(words) ? 0 : 127)
}

let arguments = pythonArguments(CommandLine.arguments)
guard let cfg = try? String(contentsOfFile: venv + "/pyvenv.cfg", encoding: .utf8) else { fallback(arguments, "no pyvenv.cfg in the venv") }
var home: String? = nil
for line in cfg.split(separator: "\n") {
    let parts = line.split(separator: "=", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
    if parts.count == 2 && parts[0] == "home" { home = parts[1] }
}
guard let home = home else { fallback(arguments, "no home in pyvenv.cfg") }
let library = (home as NSString).deletingLastPathComponent + "/Python"
guard let handle = dlopen(library, RTLD_NOW | RTLD_GLOBAL) else {
    let why = dlerror().map { String(cString: $0) } ?? "no reason given"
    fallback(arguments, "couldn't open " + library + ": " + why)
}
guard let symbol = dlsym(handle, "Py_BytesMain") else { fallback(arguments, "no Py_BytesMain in " + library) }
typealias BytesMain = @convention(c) (Int32, UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>?) -> Int32
let bytesMain = unsafeBitCast(symbol, to: BytesMain.self)
setenv("PYTHONEXECUTABLE", python3, 1)
// Never freed: they last the whole process.
var cargs = arguments.map { strdup($0) } + [nil]
exit(bytesMain(Int32(arguments.count), &cargs))
