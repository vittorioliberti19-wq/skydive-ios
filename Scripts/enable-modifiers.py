"""Press modifiers before their key. iOS drops them when both arrive in one report."""
from pathlib import Path

path = Path('Rust/DeviceHubFFI/src/protocol.rs')
text = path.read_text()
for before, after in [
    ('''            if next.insert(usage, modifiers).is_some() {
                return Err(invalid_keyboard_transition());
            }
            sink.replace(keyboard_usages(&next)?)
                .await
                .map_err(|error| classify_hid_error(error, "keyboard_input"))?;
            cleanup.pressed_keys = next;
            tokio::time::sleep(INPUT_TAP_HOLD).await;
''', '''            if next.insert(usage, modifiers).is_some() {
                return Err(invalid_keyboard_transition());
            }
            let mut held = keyboard_usages(&next)?;
            held.retain(|key| key.raw() >= 0xE0 || previous.contains_key(&key.raw().into()));
            if modifiers != 0 {
                sink.replace(held.clone())
                    .await
                    .map_err(|error| classify_hid_error(error, "keyboard_input"))?;
                cleanup.pressed_keys = next.clone();
                tokio::time::sleep(MODIFIER_GAP).await;
            }
            sink.replace(keyboard_usages(&next)?)
                .await
                .map_err(|error| classify_hid_error(error, "keyboard_input"))?;
            cleanup.pressed_keys = next;
            tokio::time::sleep(INPUT_TAP_HOLD).await;
            if modifiers != 0 {
                sink.replace(held)
                    .await
                    .map_err(|error| classify_hid_error(error, "keyboard_input"))?;
                tokio::time::sleep(MODIFIER_GAP).await;
            }
'''),
    ('const INPUT_TAP_HOLD: Duration', 'const MODIFIER_GAP: Duration = Duration::from_millis(20);\nconst INPUT_TAP_HOLD: Duration'),
    ('vec![vec![0x04, 0x05, 0xE0, 0xE1], vec![0x05, 0xE1]]',
     'vec![vec![0x05, 0xE0, 0xE1], vec![0x04, 0x05, 0xE0, 0xE1], vec![0x05, 0xE0, 0xE1], vec![0x05, 0xE1]]'),
    ('vec![vec![0x04, 0xE0, 0xE7], Vec::new()]', 'vec![vec![0xE0, 0xE7], vec![0x04, 0xE0, 0xE7]]'),
]:
    if text.count(before) != 1:
        raise SystemExit(f'Unexpected source: {before[:60]!r}')
    text = text.replace(before, after)
path.write_text(text)
