// Foldable iPhones have one capture source and one touch surface per panel.
// CoreDevice defaults to the outer panel, which is off while the phone is open.
use idevice::core_device::CoreDeviceServiceClient;

const DEVICE_INFO_SERVICE: &str = "com.apple.coredevice.deviceinfo";
const DISPLAY_QUERY_TIMEOUT: Duration = Duration::from_secs(2);

/// The lit panel: its capture identifier, touch surface and clockwise quarter turns.
#[derive(Clone, Debug, PartialEq, Eq)]
struct ActivePanel {
    unique_id: String,
    surface: u64,
    turns: u8,
}

/// `(display unique id, touch surface)` pairs, one per panel.
fn panel_surfaces(surfaces: &[idevice::core_device::HidSurface]) -> Vec<(String, u64)> {
    surfaces.iter().filter_map(|surface| {
        let id = surface.product.as_deref()?
            .strip_prefix("CoreDevice touchscreen(")?.strip_suffix(')')?;
        (id != "nil" && !id.is_empty()).then(|| (id.to_owned(), surface.service_id))
    }).collect()
}

/// `None` while the phone is between panels; the caller keeps its last answer.
fn active_panel(info: &plist::Value, surfaces: &[(String, u64)]) -> Option<ActivePanel> {
    let displays = info.as_dictionary()?.get("displays")?.as_array()?;
    let panels: Vec<_> = displays.iter().filter_map(|value| {
        let display = value.as_dictionary()?;
        if display.get("active")?.as_boolean()? {
            let unique_id = display.get("uniqueId")?.as_string()?.to_owned();
            let surface = surfaces.iter().find(|(id, _)| *id == unique_id)?.1;
            let turns = match display.get("currentOrientation").and_then(|v| v.as_string()) {
                Some("rot90") => 1, Some("rot180") => 2, Some("rot270") => 3, _ => 0,
            };
            Some(ActivePanel { unique_id, surface, turns })
        } else { None }
    }).collect();
    match panels.as_slice() { [only] => Some(only.clone()), _ => None }
}

struct Panels {
    surfaces: Vec<(String, u64)>,
    client: Option<CoreDeviceServiceClient<Box<dyn idevice::ReadWrite>>>,
    current: std::sync::Mutex<Option<ActivePanel>>,
}

impl Panels {
    /// Single-panel phones never query displays and keep the original path.
    fn new(surfaces: Vec<(String, u64)>) -> Self {
        Self { surfaces, client: None, current: std::sync::Mutex::new(None) }
    }
    fn foldable(&self) -> bool { self.surfaces.len() > 1 }
}

async fn query_panel(
    client: &mut Option<CoreDeviceServiceClient<Box<dyn idevice::ReadWrite>>>,
    surfaces: &[(String, u64)],
    adapter: &mut tcp::handle::AdapterHandle,
    handshake: &RsdHandshake,
) -> Option<ActivePanel> {
    let work = async {
        if client.is_none() {
            let port = handshake.services.get(DEVICE_INFO_SERVICE)?.port;
            let stream = adapter.connect_to_service_port(port).await.ok()?;
            *client = Some(CoreDeviceServiceClient::new(stream).await.ok()?);
        }
        client.as_mut()?.invoke("com.apple.coredevice.feature.getdisplayinfo", None).await.ok()
    };
    match tokio::time::timeout(DISPLAY_QUERY_TIMEOUT, work).await.ok().flatten() {
        Some(info) => active_panel(&info, surfaces),
        None => { *client = None; None }
    }
}

#[cfg(test)]
mod foldable_tests {
    use super::*;
    fn info(outer: bool, inner: bool) -> plist::Value {
        let display = |id: &str, active: bool, turn: &str| {
            let mut d = plist::Dictionary::new();
            d.insert("uniqueId".into(), id.into());
            d.insert("active".into(), active.into());
            d.insert("currentOrientation".into(), turn.into());
            plist::Value::Dictionary(d)
        };
        let mut root = plist::Dictionary::new();
        root.insert("displays".into(), plist::Value::Array(vec![
            display("outer", outer, "rot0"), display("inner", inner, "rot90")]));
        plist::Value::Dictionary(root)
    }
    #[test]
    fn follows_the_lit_panel_and_waits_between_panels() {
        let surfaces = vec![("outer".to_owned(), 257), ("inner".to_owned(), 258)];
        let closed = active_panel(&info(true, false), &surfaces).unwrap();
        assert_eq!((closed.unique_id.as_str(), closed.surface, closed.turns), ("outer", 257, 0));
        let open = active_panel(&info(false, true), &surfaces).unwrap();
        assert_eq!((open.unique_id.as_str(), open.surface, open.turns), ("inner", 258, 1));
        assert_eq!(active_panel(&info(true, true), &surfaces), None);
        assert_eq!(active_panel(&info(false, false), &surfaces), None);
    }
    #[test]
    fn reads_the_panel_from_the_surface_name() {
        let surface = |id, name: &str| idevice::core_device::HidSurface {
            service_id: id, product: Some(name.into()), primary_usage: None, primary_usage_page: None };
        assert_eq!(panel_surfaces(&[surface(257, "CoreDevice touchscreen(987-654-321)"),
            surface(258, "CoreDevice touchscreen(123-456-789)"), surface(512, "CoreDevice keyboard"),
            surface(1281, "CoreDevice touchscreenGesture")]),
            vec![("987-654-321".into(), 257), ("123-456-789".into(), 258)]);
        assert!(panel_surfaces(&[surface(257, "CoreDevice touchscreen(nil)")]).is_empty());
    }
}
