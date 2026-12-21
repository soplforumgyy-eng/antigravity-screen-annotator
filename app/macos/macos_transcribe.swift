import Foundation
import Speech

let args = CommandLine.arguments
if args.count < 2 {
    fputs("Usage: macos_transcribe <audio-file-path> [locale]\n", stderr)
    exit(2)
}

let audioPath = args[1]
let localeId = args.count >= 3 ? args[2] : "zh-CN"
let audioURL = URL(fileURLWithPath: audioPath)

guard FileManager.default.fileExists(atPath: audioPath) else {
    fputs("Audio file not found: \(audioPath)\n", stderr)
    exit(3)
}

func waitUntil(_ timeoutSeconds: TimeInterval, done: () -> Bool) -> Bool {
    let deadline = Date().addingTimeInterval(timeoutSeconds)
    while !done() && Date() < deadline {
        RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.05))
    }
    return done()
}

var authDone = false
var authStatus: SFSpeechRecognizerAuthorizationStatus = .notDetermined

SFSpeechRecognizer.requestAuthorization { status in
    authStatus = status
    authDone = true
}

if !waitUntil(30, done: { authDone }) {
    fputs("Speech authorization timed out.\n", stderr)
    exit(4)
}

guard authStatus == .authorized else {
    fputs("SPEECH_AUTH_DENIED: \(authStatus.rawValue)\n", stderr)
    exit(4)
}

guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: localeId)) ?? SFSpeechRecognizer() else {
    fputs("Speech recognizer unavailable for locale: \(localeId)\n", stderr)
    exit(5)
}

guard recognizer.isAvailable else {
    fputs("Speech recognizer is currently unavailable.\n", stderr)
    exit(6)
}

func runRecognition(onDevice: Bool) -> (text: String, error: Error?) {
    let request = SFSpeechURLRecognitionRequest(url: audioURL)
    request.shouldReportPartialResults = false
    request.requiresOnDeviceRecognition = onDevice
    request.taskHint = .dictation

    var finished = false
    var resultText = ""
    var resultError: Error?

    let task = recognizer.recognitionTask(with: request) { result, error in
        if let result = result {
            resultText = result.bestTranscription.formattedString
            if result.isFinal {
                finished = true
            }
        }
        if let error = error {
            resultError = error
            finished = true
        }
    }

    if !waitUntil(90, done: { finished }) {
        task.cancel()
        return (resultText, NSError(domain: "ScreenAnnotator", code: 7, userInfo: [NSLocalizedDescriptionKey: "Speech recognition timed out."]))
    }
    return (resultText, resultError)
}

func formatError(_ err: Error) -> String {
    let ns = err as NSError
    return "[\(ns.domain) \(ns.code)] \(ns.localizedDescription)"
}

var attempt = runRecognition(onDevice: recognizer.supportsOnDeviceRecognition)
if attempt.text.isEmpty && recognizer.supportsOnDeviceRecognition {
    // 离线失败时回退到 Apple 系统语音识别
    attempt = runRecognition(onDevice: false)
}
if attempt.text.isEmpty && (attempt.error?.localizedDescription == "Retry") {
    // Apple 语音服务偶发 Retry，稍等后重试一次
    Thread.sleep(forTimeInterval: 0.6)
    attempt = runRecognition(onDevice: false)
}

if !attempt.text.isEmpty {
    print(attempt.text)
    exit(0)
}

if let err = attempt.error {
    fputs("Recognition error: \(formatError(err))\n", stderr)
    exit(8)
}

print("")
exit(0)
