import Foundation

/// The layout iOS applies to hardware keys, which follows the phone's keyboard.
public enum PhoneKeyboardLayout: Sendable { case us, spanish }

/// Transient input only. Never serialize these events into diagnostics.
public enum PhoneInputEvent: Sendable, Equatable {
    case tap(x: Double, y: Double)
    case touch(x: Double, y: Double, phase: Phase)
    case character(Character)
    /// The key for this character while Option is held.
    case option(Character)
    case releaseAll
    public enum Phase: Sendable { case began, moved, ended }

    /// Keystrokes for one character. Events name keys by their US position; the
    /// phone turns them into characters with the layout of its own keyboard.
    public static func strokes(_ character: Character, layout: PhoneKeyboardLayout = .us) -> [Self]? {
        let accents: [Character: (mark: Character, letter: Character)] = [
            "á": ("´","a"), "é": ("´","e"), "í": ("´","i"), "ó": ("´","o"), "ú": ("´","u"),
            "Á": ("´","A"), "É": ("´","E"), "Í": ("´","I"), "Ó": ("´","O"), "Ú": ("´","U"),
            "ñ": ("~","n"), "Ñ": ("~","N"), "ü": ("¨","u"), "Ü": ("¨","U")]
        let plain: Character = switch character {
        case "’", "‘": "'"
        case "“", "”": "\""
        default: character
        }
        if layout == .spanish {
            // Measured on an iPhone with the Spanish keyboard.
            let keys: [Character: Character] = [
                "\"": "@", "&": "^", "/": "&", "(": "*", ")": "(", "=": ")", "'": "-", "?": "_",
                "¡": "=", "¿": "+", "+": "]", "*": "}", "ñ": ";", "Ñ": ":", "<": "`", ">": "~",
                ";": "<", ":": ">", "-": "/", "_": "?"]
            let options: [Character: Character] = ["|": "1", "@": "2", "#": "3", "[": "[", "]": "]", "{": "'", "}": "\\"]
            if let key = keys[plain] { return [.character(key)] }
            if let key = options[plain] { return [.option(key)] }
            if let accent = accents[plain] { return [.character(accent.mark == "´" ? "'" : "\""), .character(accent.letter)] }
            switch plain {
            case "`": return [.character("["), .character(" ")]
            case "^": return [.character("{"), .character(" ")]
            case "~": return [.option(";"), .character(" ")]
            case "\\": return nil
            default: break
            }
        } else {
            if let accent = accents[plain] {
                return [.option(accent.mark == "´" ? "e" : accent.mark == "~" ? "n" : "u"), .character(accent.letter)]
            }
            if plain == "¿" { return [.option("?")] }
            if plain == "¡" { return [.option("1")] }
        }
        guard let ascii = plain.asciiValue, (32...126).contains(ascii) else { return nil }
        return [.character(plain)]
    }
}

/// Delivers one bounded action. Acceptance means the transport accepted the
/// commands, not that the target app produced the intended result.
@MainActor public enum PhoneInputDelivery {
    public enum Failure: Error { case invalidAction, contextChanged }
    public static func deliver(
        _ action: PhoneAction,
        settleVertical: Bool = false,
        layout: PhoneKeyboardLayout = .us,
        contextIsValid: @MainActor () -> Bool,
        send: @MainActor (PhoneInputEvent) async throws -> Void,
        sleep: @MainActor (Double) async throws -> Void = { try await Task.sleep(for: .seconds($0)) }
    ) async throws {
        // Validate the entire text/gesture before the first side effect.
        guard action.inputValidationError == nil else { throw Failure.invalidAction }
        if case let .typeText(text) = action, !text.allSatisfy({ PhoneInputEvent.strokes($0, layout: layout) != nil }) {
            throw Failure.invalidAction
        }
        func check() throws {
            try Task.checkCancellation()
            guard contextIsValid() else { throw Failure.contextChanged }
        }
        do {
            try check()
            switch action {
            case let .tap(x, y): try await send(.tap(x: x, y: y))
            case let .swipe(x, y, endX, endY, duration):
                try await send(.touch(x: x, y: y, phase: .began))
                let settle = settleVertical && abs(endY - y) > abs(endX - x)
                let steps = 12
                for index in 1...steps {
                    try await sleep(duration / Double(steps))
                    try check()
                    let t = Double(index) / Double(steps)
                    let fraction = settle ? t * (2 - t) : t
                    try await send(.touch(x: x + (endX - x) * fraction,
                                          y: y + (endY - y) * fraction,
                                          phase: index == steps && !settle ? .ended : .moved))
                }
                if settle {
                    try await sleep(0.12)
                    try check()
                    try await send(.touch(x: endX, y: endY, phase: .ended))
                }
            case let .typeText(text):
                for character in text {
                    try check()
                    for stroke in PhoneInputEvent.strokes(character, layout: layout) ?? [] { try await send(stroke) }
                    try await sleep(text.count > 32 ? 0.03 : 0.06)
                }
            case .wait, .finish: throw Failure.invalidAction
            }
            try check()
        } catch {
            // Best effort even on cancellation; the session also releases input
            // on teardown. A partial gesture/string is never replayed here.
            try? await send(.releaseAll)
            throw error
        }
    }
}
