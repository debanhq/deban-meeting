// What quitting asks, and what it then tells the service. The service is a stand-in that
// prints the words it is given; no window or dialog is shown.
// Arguments: the port the status is read from; the numbers of the buttons to press, in
// turn, separated by commas; "stays" if the service is not to exit until told "now", or
// "memory" to ask only whether the service holds something in memory alone.
import AppKit

let port = UInt16(CommandLine.arguments[1])!
var choices = CommandLine.arguments[2].split(separator: ",").map { Int($0)! }
let stays = CommandLine.arguments[3] == "stays"

let service = Process()
service.executableURL = URL(fileURLWithPath: "/bin/sh")
service.arguments = ["-c", stays ? "while read word; do echo \"$word\"; [ \"$word\" = now ] && exit; done"
                                 : "read word; echo \"$word\""]
let said = Pipe()
service.standardOutput = said
var environment: [String: String] = [:]
let quitting = QuitAfterSaving(service: service, environment: &environment, statusKey: "key")
quitting.patience = 0.5
quitting.showsPanel = false
try service.run()

if CommandLine.arguments[3] == "memory" {
    let answered = DispatchSemaphore(value: 0)
    var holds = false
    quitting.heldInMemory(port: port) { holds = $0; answered.signal() }
    _ = answered.wait(timeout: .now() + 8)
    service.terminate()
    print(holds)
    exit(0)
}

var asked: [[String]] = []
var replied: Bool?
quitting.confirm = { _, message, buttons, answer in
    asked.append([message] + buttons)
    if !choices.isEmpty { answer(choices.removeFirst()) }  // unanswered: the person is away
}
quitting.reply = { replied = $0 }
_ = quitting.shouldTerminate(port: port)

RunLoop.main.add(Timer(timeInterval: 0.05, repeats: true) { _ in }, forMode: .default)
let end = Date().addingTimeInterval(8)
while replied == nil && Date() < end { _ = RunLoop.main.run(mode: .default, before: end) }
if service.isRunning { service.terminate() }
let words = String(data: said.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)!
let result: [String: Any] = ["asked": asked, "replied": replied as Any? ?? NSNull(),
                             "said": words.split(whereSeparator: \.isWhitespace).map(String.init)]
print(String(data: try JSONSerialization.data(withJSONObject: result), encoding: .utf8)!)
