"""Follow the lit panel of a foldable iPhone. Patch only the disposable build tree."""
from pathlib import Path


def patch(path, changes):
    text = path.read_text()
    for before, after, count in changes:
        if text.count(before) != count:
            raise SystemExit(f'Unexpected source for {path.name}: {before[:60]!r}')
        text = text.replace(before, after)
    path.write_text(text)


hid = Path('Vendor/idevice/idevice/src/services/core_device/hid.rs')
patch(hid, [
    ('    touch: TouchState,\n    keyboards:', '    touch: TouchState,\n    route: (u64, u8),\n    next_route: (u64, u8),\n    keyboards:', 1),
    ('            touch: TouchState::default(),\n', '            touch: TouchState::default(),\n'
     '            route: (DIGITIZER_SURFACE_MAIN_TOUCHSCREEN, 0),\n'
     '            next_route: (DIGITIZER_SURFACE_MAIN_TOUCHSCREEN, 0),\n', 2),
    ('''        let mut next = self.touch;
        let sample = next.transition(event)?;
        self.send_report(
            DIGITIZER_SURFACE_MAIN_TOUCHSCREEN,
            build_touchscreen_report(sample.state, sample.point, timestamp),
        )
''', '''        let mut next = self.touch;
        let sample = next.transition(event)?;
        // A contact ends on the panel where it began, even if the phone folds.
        if matches!(event, TouchEvent::Down(_)) {
            self.route = self.next_route;
        }
        let (surface, turns) = self.route;
        self.send_report(
            surface,
            build_touchscreen_report(sample.state, sample.point.on_panel(turns), timestamp),
        )
''', 1),
    ('''    pub const fn new(x: u16, y: u16) -> Self {
        Self { x, y }
    }
''', '''    pub const fn new(x: u16, y: u16) -> Self {
        Self { x, y }
    }

    /// Screenshots are upright; touch reports use the panel's own axes.
    pub const fn on_panel(self, turns: u8) -> Self {
        let (x, y) = (self.x, self.y);
        match turns {
            1 => Self::new(y, u16::MAX - x),
            2 => Self::new(u16::MAX - x, u16::MAX - y),
            3 => Self::new(u16::MAX - y, x),
            _ => self,
        }
    }
''', 1),
    ('    /// Register the captured Universal Control virtual-keyboard surface and\n',
     '''    /// Choose the panel for the next contact.
    pub fn route_touch(&mut self, surface: u64, turns: u8) {
        self.next_route = (surface, turns);
    }

    /// Register the captured Universal Control virtual-keyboard surface and
''', 1),
])

src = Path('Rust/DeviceHubFFI/src')
patch(src / 'protocol.rs', [
    ('    emitter: &EventEmitter,\n) -> Result<crate::png::PngDimensions, PublicFailure> {\n    let screenshot = stage(',
     '    emitter: &EventEmitter,\n    panel: Option<&str>,\n) -> Result<crate::png::PngDimensions, PublicFailure> {\n    let screenshot = stage(', 1),
    ('screenshot_client.take_screenshot(None, ImageFormat::Png)', 'screenshot_client.take_screenshot(panel, ImageFormat::Png)', 1),
    ('    read_probe_frame(&mut screenshot_client, emitter).await\n', '    read_probe_frame(&mut screenshot_client, emitter, None).await\n', 1),
    ('read_probe_frame(&mut screen, emitter).await', 'read_probe_frame(&mut screen, emitter, panel).await', 2),
    ('''    let keyboard_service_id = stage(INPUT_TIMEOUT, input_service_connection_failed(),
        universal_hid.create_keyboard_service''', '''    let mut panels = Panels::new(tokio::time::timeout(DISPLAY_QUERY_TIMEOUT,
        universal_hid.list_connected_services()).await.ok().and_then(Result::ok)
        .map(|surfaces| panel_surfaces(&surfaces)).unwrap_or_default());
    let foldable = panels.foldable();
    let keyboard_service_id = stage(INPUT_TIMEOUT, input_service_connection_failed(),
        universal_hid.create_keyboard_service''', 1),
    ('''            // Reuse the service between frames. Reconnect if iOS closes it.
''', '''            let lit = if foldable {
                // Between panels, keep looking instead of sending a dark screen.
                let mut found = None;
                for _ in 0..20 {
                    found = query_panel(&mut panels.client, &panels.surfaces, adapter, handshake).await;
                    if found.is_some() { break; }
                    tokio::time::sleep(Duration::from_millis(50)).await;
                }
                if found.is_some() { *panels.current.lock().expect("panel lock") = found.clone(); }
                found.or_else(|| current.lock().expect("panel lock").clone())
            } else { None };
            let panel = lit.as_ref().map(|panel| panel.unique_id.as_str());
            // Reuse the service between frames. Reconnect if iOS closes it.
''', 1),
    ('''            update_geometry_orientation(&mut geometry, &initial_orientation)?;
            emitter.display_geometry(geometry)?;
            emitter.phase(DhConnectionPhase::Ready''', '''            if foldable {
                // The capture is already upright and carries its own shape.
                geometry.orientation = DhOrientation::Portrait as u32;
                geometry.non_flat_orientation = DhOrientation::Portrait as u32;
            } else {
                update_geometry_orientation(&mut geometry, &initial_orientation)?;
            }
            emitter.display_geometry(geometry)?;
            emitter.phase(DhConnectionPhase::Ready''', 1),
    ('''                    if let Err(failure) = handle_control_command(command, None, 0,''',
     '''                    if let Some(panel) = current.lock().expect("panel lock").as_ref() {
                        universal_hid.route_touch(panel.surface, panel.turns);
                    }
                    if let Err(failure) = handle_control_command(command, None, 0,''', 1),
])
# The input branch reads the panel while the capture future owns the query client.
patch(src / 'protocol.rs', [
    ('    let foldable = panels.foldable();\n',
     '    let foldable = panels.foldable();\n    let Panels { surfaces, client: panel_client, current } = &mut panels;\n    let current = &*current;\n', 1),
    ('query_panel(&mut panels.client, &panels.surfaces, adapter, handshake)', 'query_panel(panel_client, surfaces, adapter, handshake)', 1),
    ('*panels.current.lock()', '*current.lock()', 1),
])
(src / 'foldable.rs').write_bytes((Path(__file__).resolve().parents[1] / 'Patches/foldable.rs').read_bytes())
with (src / 'protocol.rs').open('a') as file:
    file.write('include!("foldable.rs");\n')
