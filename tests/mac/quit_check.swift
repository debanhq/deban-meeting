// What quitting asks, and what it then tells the service. The service is a stand-in that
// prints the word it is given and exits at once, so no window or dialog ever appears.
// Arguments: the port the status is read from, the number of the button to press.
import AppKit

let port = UInt16(CommandLine.arguments[1])!
let choice = Int(CommandLine.arguments[2])!

let service = Process()
service.executableURL = URL(fileURLWithPath: "/bin/sh")
service.arguments = ["-c", "read word; echo \"$word\""]
let said = Pipe()
service.standardOutput = said
var environment: [String: String] = [:]
let quitting = QuitAfterSaving(service: service, environment: &environment, statusKey: "key")
try service.run()

var asked: [String] = []
var replied: Bool?
quitting.confirm = { _, message, buttons, answer in
    asked = [message] + buttons
    answer(choice)
}
quitting.reply = { replied = $0 }
_ = quitting.shouldTerminate(port: port)

RunLoop.main.add(Timer(timeInterval: 0.05, repeats: true) { _ in }, forMode: .default)
let end = Date().addingTimeInterval(10)
while replied == nil && Date() < end { _ = RunLoop.main.run(mode: .default, before: end) }
if replied != true { service.terminate() }
let word = String(data: said.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)!
let result: [String: Any] = ["asked": asked, "replied": replied as Any? ?? NSNull(),
                             "said": word.trimmingCharacters(in: .whitespacesAndNewlines)]
print(String(data: try JSONSerialization.data(withJSONObject: result), encoding: .utf8)!)
