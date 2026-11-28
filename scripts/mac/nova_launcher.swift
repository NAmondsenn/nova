// Nova.app's executable, Contents/MacOS/Nova, which install.sh builds on the Mac with
// `swiftc -O`. It runs the venv's Python inside this very process, so macOS names the
// process Nova (Activity Monitor, the microphone indicator and its prompt) and keys the
// microphone and Accessibility grants to Nova.app, rather than to Python.
//
// It finds the base Python from the venv's pyvenv.cfg ("home = <base>/bin"), loads the
// framework's library beside that folder (<base>/Python), sets PYTHONEXECUTABLE to the
// venv's python3, so sys.executable and sys.prefix are the venv's, and hands its arguments
// to Py_BytesMain, exiting with what that returns. Given no arguments, or only the -psn_ one
// an older macOS adds when an app is opened, Nova.app is being opened by hand, so it runs the
// launcher with --open. If Python can't be loaded it runs the venv's python3 instead, with
// the same arguments: macOS then names the process Python, but Nova still runs.
import Foundation

let app = NSHomeDirectory() + "/Library/Application Support/Nova/app"
let venv = NSHomeDirectory() + "/Library/Application Support/Nova/app/venv"
let python3 = venv + "/bin/python3"

var arguments = CommandLine.arguments
if arguments.count == 1 || (arguments.count == 2 && arguments[1].hasPrefix("-psn_")) {
    arguments = [arguments[0], app + "/scripts/mac/launcher.py", "--open"]
}

// The arguments as C wants them, ending in nil. Never freed: they last the whole process.
func cArguments(_ list: [String]) -> [UnsafeMutablePointer<CChar>?] {
    return list.map { strdup($0) } + [nil]
}

func fallback(_ why: String) -> Never {
    fputs("Nova: \(why), so running \(python3) instead\n", stderr)
    var list = arguments
    list[0] = python3
    let cargs = cArguments(list)
    execv(python3, cargs)
    perror("execv")
    exit(127)
}

guard let cfg = try? String(contentsOfFile: venv + "/pyvenv.cfg", encoding: .utf8) else {
    fallback("there's no readable pyvenv.cfg")
}
var home: String? = nil
for line in cfg.split(separator: "\n") {
    let parts = line.split(separator: "=", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
    if parts.count == 2 && parts[0] == "home" { home = parts[1] }
}
guard let home = home else { fallback("pyvenv.cfg has no home") }
let library = (home as NSString).deletingLastPathComponent + "/Python"
guard let handle = dlopen(library, RTLD_NOW | RTLD_GLOBAL) else {
    let why = dlerror().map { String(cString: $0) } ?? "no reason given"
    fallback("\(library) couldn't be loaded (\(why))")
}
guard let symbol = dlsym(handle, "Py_BytesMain") else { fallback("\(library) has no Py_BytesMain") }
typealias BytesMain = @convention(c) (Int32, UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>?) -> Int32
let bytesMain = unsafeBitCast(symbol, to: BytesMain.self)
setenv("PYTHONEXECUTABLE", python3, 1)
var cargs = cArguments(arguments)
exit(bytesMain(Int32(arguments.count), &cargs))
