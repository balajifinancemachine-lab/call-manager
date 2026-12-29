#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod theme;

use chrono::Local;
use eframe::egui::{self, Color32, Margin, RichText, Stroke};
use std::collections::VecDeque;
use std::fs;
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::io::Write;
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::Arc;
use std::thread;
use theme::{accent_btn, apply_theme, card_frame, header_bar, nav_pill, stat_card, Palette};

struct BusyGuard(Arc<AtomicBool>);
impl Drop for BusyGuard {
    fn drop(&mut self) {
        self.0.store(false, Ordering::SeqCst);
    }
}

#[derive(Default, serde::Deserialize)]
struct CallManagerConfig {
    #[serde(default)]
    volume: Option<u32>,
    #[serde(default)]
    keep_awake: Option<bool>,
    #[serde(default)]
    theme: String,
}

fn load_call_manager_config(root: &std::path::Path) -> CallManagerConfig {
    let p = root.join("call_manager_data").join("config").join("config.json");
    std::fs::read_to_string(p)
        .ok()
        .and_then(|s| serde_json::from_str::<CallManagerConfig>(&s).ok())
        .unwrap_or_default()
}

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

enum BgMsg {
    Devices(Result<Vec<String>, String>),
    Action { label: String, result: Result<String, String>, refresh_after: bool },
}

fn app_dir() -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        let mut cur = exe.parent();
        for _ in 0..4 {
            let Some(d) = cur else { break };
            if d.join("numbers.txt").exists() || d.join("Cargo.toml").exists() {
                return d.to_path_buf();
            }
            cur = d.parent();
        }
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

fn find_adb_bin() -> String {
    let bundled = app_dir().join("call_manager_data").join("scrcpy").join("adb.exe");
    if bundled.is_file() {
        return bundled.to_string_lossy().into_owned();
    }
    which::which("adb")
        .map(|p| p.to_string_lossy().into_owned())
        .unwrap_or_else(|_| "adb".to_string())
}

fn run_adb(adb_bin: &str, serial: &str, args: &[&str]) -> Result<String, String> {
    let mut cmd = Command::new(adb_bin);
    if !serial.trim().is_empty() {
        cmd.args(["-s", serial.trim()]);
    }
    cmd.args(args);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let out = cmd.output().map_err(|e| format!("adb failed: {e}"))?;
    let stdout = String::from_utf8_lossy(&out.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
    if out.status.success() {
        Ok(stdout)
    } else {
        Err(if !stderr.is_empty() { stderr } else if !stdout.is_empty() { stdout } else { format!("adb exited with {}", out.status) })
    }
}

fn parse_adb_devices(raw: &str) -> Vec<String> {
    raw.lines()
        .filter(|l| !l.trim().is_empty() && !l.starts_with("List of") && !l.starts_with('*'))
        .filter_map(|l| {
            let mut it = l.split_whitespace();
            let ser = it.next()?;
            let st = it.next()?;
            if st == "device" { Some(ser.to_string()) } else { None }
        })
        .collect()
}

fn normalize_address(addr: &str, default_port: u16) -> Result<String, String> {
    let t = addr.trim();
    if t.is_empty() || t.starts_with('-') || t.chars().any(char::is_whitespace) {
        return Err("Enter a valid host:port or IP address.".to_string());
    }
    let (host, port_s) = if let Some(rest) = t.strip_prefix('[') {
        let (h, p) = rest.split_once("]:").ok_or_else(|| "Invalid IPv6 endpoint (expected [host]:port)".to_string())?;
        (format!("[{h}]"), p.to_string())
    } else if let Some((h, p)) = t.rsplit_once(':') {
        (h.to_string(), p.to_string())
    } else {
        (t.to_string(), default_port.to_string())
    };
    if host.is_empty() {
        return Err("Host cannot be empty.".to_string());
    }
    let port: u16 = port_s.parse().map_err(|_| "Port must be 1..65535.".to_string())?;
    if port == 0 {
        return Err("Port must be 1..65535.".to_string());
    }
    Ok(format!("{host}:{port}"))
}

fn normalize_phone(raw: &str) -> Option<String> {
    let mut out = String::new();
    for (i, c) in raw.trim().chars().enumerate() {
        if c == '+' && i == 0 && out.is_empty() {
            out.push(c);
        } else if c.is_ascii_digit() {
            out.push(c);
        }
    }
    let digits = out.chars().filter(|c| c.is_ascii_digit()).count();
    if (7..=15).contains(&digits) { Some(out) } else { None }
}

fn count_saved_numbers(text: &str) -> usize {
    text.lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
        .count()
}

#[derive(PartialEq)]
enum Tab { Devices, Dialer, Numbers, Logs }

struct CallManagerApp {
    adb_bin: String,
    tab: Tab,
    devices: Vec<String>,
    selected_device: String,
    wifi_addr: String,
    phone_input: String,
    volume: u32,
    keep_awake: bool,
    numbers_path: PathBuf,
    numbers_text: String,
    numbers_dirty: bool,
    logs: VecDeque<String>,
    status: String,
    busy: Arc<AtomicBool>,
    dark: bool,
    tx: Sender<BgMsg>,
    rx: Receiver<BgMsg>,
}

impl CallManagerApp {
    fn new(ctx: &egui::Context) -> Self {
        let root = app_dir();
        let cfg = load_call_manager_config(&root);
        let dark = cfg.theme.eq_ignore_ascii_case("dark");
        apply_theme(ctx, dark);
        let adb_bin = find_adb_bin();
        let numbers_path = root.join("numbers.txt");
        let (numbers_text, initial_status) = match fs::read_to_string(&numbers_path) {
            Ok(txt) => (txt, "Scanning...".to_string()),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => (String::new(), "Scanning...".to_string()),
            Err(e) => (String::new(), format!("numbers.txt read err: {e}")),
        };
        let (tx, rx) = mpsc::channel();
        let mut app = Self {
            adb_bin,
            tab: Tab::Devices,
            devices: Vec::new(),
            selected_device: String::new(),
            wifi_addr: String::new(),
            phone_input: String::new(),
            volume: cfg.volume.unwrap_or(80).min(100),
            keep_awake: cfg.keep_awake.unwrap_or(true),
            numbers_path,
            numbers_text,
            numbers_dirty: false,
            logs: VecDeque::new(),
            status: initial_status,
            busy: Arc::new(AtomicBool::new(false)),
            dark,
            tx,
            rx,
        };
        app.log("Call Manager (Native Rust) started");
        app.refresh_devices(ctx);
        app
    }
    fn log(&mut self, msg: impl Into<String>) {
        self.logs.push_back(format!("[{}] {}", Local::now().format("%H:%M:%S"), msg.into()));
        while self.logs.len() > 300 {
            self.logs.pop_front();
        }
    }
    fn refresh_devices(&mut self, ctx: &egui::Context) {
        if self.busy.swap(true, Ordering::SeqCst) { return; }
        self.status = "Scanning...".to_string();
        let adb = self.adb_bin.clone();
        let tx = self.tx.clone();
        let ctx_c = ctx.clone();
        let busy_flag = Arc::clone(&self.busy);
        thread::spawn(move || {
            let _guard = BusyGuard(busy_flag);
            let res = run_adb(&adb, "", &["devices", "-l"]).map(|o| parse_adb_devices(&o));
            let _ = tx.send(BgMsg::Devices(res));
            ctx_c.request_repaint();
        });
    }
    fn spawn_adb_action(
        &mut self,
        ctx: &egui::Context,
        label: impl Into<String>,
        serial: String,
        cmds: Vec<Vec<String>>,
        refresh_after: bool,
    ) {
        if self.busy.swap(true, Ordering::SeqCst) { return; }
        let label = label.into();
        self.status = format!("{label}...");
        let adb = self.adb_bin.clone();
        let tx = self.tx.clone();
        let ctx_c = ctx.clone();
        let busy_flag = Arc::clone(&self.busy);
        thread::spawn(move || {
            let _guard = BusyGuard(busy_flag);
            let mut last = Ok(String::new());
            for args in cmds {
                let refs: Vec<&str> = args.iter().map(String::as_str).collect();
                match run_adb(&adb, &serial, &refs) {
                    Ok(o) => {
                        let low = o.to_ascii_lowercase();
                        if low.contains("failed to connect") || low.contains("unable to connect") || o.contains("Error:") {
                            last = Err(o);
                            break;
                        }
                        last = Ok(o);
                    }
                    Err(e) => {
                        last = Err(e);
                        break;
                    }
                }
            }
            let _ = tx.send(BgMsg::Action { label, result: last, refresh_after });
            ctx_c.request_repaint();
        });
    }
    fn poll(&mut self, ctx: &egui::Context) {
        while let Ok(msg) = self.rx.try_recv() {
            self.busy.store(false, Ordering::SeqCst);
            match msg {
                BgMsg::Devices(Ok(devs)) => {
                    self.devices = devs;
                    if !self.devices.contains(&self.selected_device) {
                        self.selected_device = self.devices.first().cloned().unwrap_or_default();
                    }
                    self.status = format!("{} online", self.devices.len());
                    self.log(format!("Online devices: {:?}", self.devices));
                }
                BgMsg::Devices(Err(e)) => {
                    self.status = "ADB error".to_string();
                    self.log(e);
                }
                BgMsg::Action { label, result, refresh_after } => {
                    match result {
                        Ok(o) => {
                            self.status = format!("{label} OK");
                            self.log(if o.is_empty() { format!("{label}: OK") } else { format!("{label}: {o}") });
                        }
                        Err(e) => {
                            self.status = format!("{label} failed");
                            self.log(format!("{label} error: {e}"));
                        }
                    }
                    if refresh_after {
                        self.refresh_devices(ctx);
                    }
                }
            }
        }
    }
}

impl eframe::App for CallManagerApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        self.poll(ctx);
        let p = Palette::new(self.dark);

        egui::TopBottomPanel::top("top").frame(egui::Frame::new().fill(p.bg).inner_margin(Margin::symmetric(14, 10))).show(ctx, |ui| {
            header_bar(ui, &p, "CM", p.indigo, "Call Manager", "USB & Wi-Fi ADB dialer, volume & numbers manager", &self.status, &mut self.dark);
            ui.add_space(6.0);
            card_frame(&p).show(ui, |ui| {
                ui.horizontal(|ui| {
                    if nav_pill(ui, &p, self.tab == Tab::Devices, "Devices").clicked() { self.tab = Tab::Devices; }
                    if nav_pill(ui, &p, self.tab == Tab::Dialer, "Dialer").clicked() { self.tab = Tab::Dialer; }
                    if nav_pill(ui, &p, self.tab == Tab::Numbers, "Numbers").clicked() { self.tab = Tab::Numbers; }
                    if nav_pill(ui, &p, self.tab == Tab::Logs, "Logs").clicked() { self.tab = Tab::Logs; }
                });
            });
        });

        let num_count = count_saved_numbers(&self.numbers_text);
        let is_busy = self.busy.load(Ordering::SeqCst);

        egui::CentralPanel::default().frame(egui::Frame::new().fill(p.bg).inner_margin(Margin::symmetric(14, 6))).show(ctx, |ui| {
            ui.horizontal(|ui| {
                stat_card(ui, &p, Color32::from_rgb(220, 252, 231), p.emerald, "D", &format!("{}", self.devices.len()), "Online Devices");
                stat_card(ui, &p, Color32::from_rgb(224, 231, 255), p.indigo, "N", &format!("{num_count}"), "Saved Numbers");
                stat_card(ui, &p, Color32::from_rgb(224, 242, 254), p.sky, "V", &format!("{}%", self.volume), "Call Volume");
                stat_card(ui, &p, Color32::from_rgb(254, 243, 199), p.amber, "L", &format!("{}", self.logs.len()), "Logs");
            });
            ui.add_space(10.0);

            match self.tab {
                Tab::Devices => {
                    card_frame(&p).show(ui, |ui| {
                        ui.horizontal_wrapped(|ui| {
                            if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("Refresh Devices").strong().color(Color32::WHITE)).fill(p.sky)).clicked() {
                                self.refresh_devices(ctx);
                            }
                            if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("Restart ADB Server").strong().color(Color32::WHITE)).fill(p.amber)).clicked() {
                                self.spawn_adb_action(
                                    ctx,
                                    "Restart ADB",
                                    String::new(),
                                    vec![vec!["kill-server".into()], vec!["start-server".into()]],
                                    true,
                                );
                            }
                            ui.add_space(16.0);
                            ui.label(RichText::new("Wi-Fi ADB IP:").strong().color(p.muted));
                            ui.add(egui::TextEdit::singleline(&mut self.wifi_addr).desired_width(200.0).hint_text("192.168.0.105:5555"));
                            if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("Connect").strong().color(Color32::WHITE)).fill(p.indigo)).clicked() {
                                match normalize_address(&self.wifi_addr, 5555) {
                                    Ok(norm) => self.spawn_adb_action(ctx, format!("Connect {norm}"), String::new(), vec![vec!["connect".into(), norm]], true),
                                    Err(e) => { self.status = "Invalid address".to_string(); self.log(e); }
                                }
                            }
                        });
                    });
                    ui.add_space(10.0);
                    card_frame(&p).show(ui, |ui| {
                        ui.set_min_height(260.0);
                        ui.label(RichText::new("Connected Android Devices").size(14.0).strong().color(p.text));
                        if self.devices.is_empty() {
                            ui.label(RichText::new("No online ADB devices detected. Connect via USB or Wi-Fi ADB above.").color(p.muted));
                        }
                        let mut action_req: Option<(String, String, Vec<Vec<String>>)> = None;
                        egui::ScrollArea::vertical().max_height(230.0).show(ui, |ui| {
                            for d in self.devices.clone() {
                                ui.horizontal(|ui| {
                                    let active = self.selected_device == d;
                                    let bg = if active { p.indigo } else { p.card_alt };
                                    let fg = if active { Color32::WHITE } else { p.text };
                                    if ui.add(egui::Button::new(RichText::new(&d).strong().color(fg)).fill(bg).stroke(Stroke::new(1.0_f32, p.border)).corner_radius(egui::CornerRadius::same(10))).clicked() {
                                        self.selected_device = d.clone();
                                    }
                                    if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("Stay On").strong().color(Color32::WHITE)).fill(p.emerald)).clicked() {
                                        action_req = Some((format!("{d} stayon=true"), d.clone(), vec![vec!["shell".into(), "svc".into(), "power".into(), "stayon".into(), "true".into()]]));
                                    }
                                    if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("Normal Sleep").strong().color(Color32::WHITE)).fill(p.sky)).clicked() {
                                        action_req = Some((format!("{d} stayon=false"), d.clone(), vec![vec!["shell".into(), "svc".into(), "power".into(), "stayon".into(), "false".into()]]));
                                    }
                                    if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("End Call").strong().color(Color32::WHITE)).fill(p.rose)).clicked() {
                                        action_req = Some((format!("{d} ENDCALL"), d.clone(), vec![vec!["shell".into(), "input".into(), "keyevent".into(), "KEYCODE_ENDCALL".into()]]));
                                    }
                                });
                            }
                        });
                        if let Some((lbl, ser, cmds)) = action_req {
                            self.spawn_adb_action(ctx, lbl, ser, cmds, false);
                        }
                    });
                }
                Tab::Dialer => {
                    card_frame(&p).show(ui, |ui| {
                        ui.label(RichText::new("ADB Phone Dialer").size(15.0).strong().color(p.text));
                        ui.add_space(6.0);
                        ui.horizontal(|ui| {
                            ui.label(RichText::new("Device:").strong().color(p.muted));
                            egui::ComboBox::from_id_salt("cm_dev")
                                .selected_text(if self.selected_device.is_empty() { "(none)" } else { &self.selected_device })
                                .show_ui(ui, |ui| {
                                    for d in &self.devices {
                                        ui.selectable_value(&mut self.selected_device, d.clone(), d);
                                    }
                                });
                            ui.add_space(12.0);
                            ui.label(RichText::new("Phone:").strong().color(p.muted));
                            ui.add(egui::TextEdit::singleline(&mut self.phone_input).desired_width(220.0).hint_text("+91 9876543210"));
                        });
                        ui.add_space(6.0);
                        ui.add(egui::Slider::new(&mut self.volume, 0..=100).text("Call Volume % (applied on dial)"));
                        ui.checkbox(&mut self.keep_awake, "Keep device awake during calls");
                        ui.add_space(6.0);
                        ui.horizontal(|ui| {
                            if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("Call Number").strong().color(Color32::WHITE)).fill(p.emerald)).clicked() {
                                if self.selected_device.is_empty() {
                                    self.status = "No device".to_string();
                                    self.log("Select an online ADB device first.");
                                } else if let Some(ph) = normalize_phone(&self.phone_input) {
                                    let vol_step = ((self.volume as f32 / 100.0) * 15.0).round() as u32;
                                    let cmds = vec![
                                        vec!["shell".into(), "svc".into(), "power".into(), "stayon".into(), if self.keep_awake { "true" } else { "false" }.into()],
                                        vec!["shell".into(), "media".into(), "volume".into(), "--stream".into(), "0".into(), "--set".into(), vol_step.to_string()],
                                        vec!["shell".into(), "am".into(), "start".into(), "-a".into(), "android.intent.action.CALL".into(), "-d".into(), format!("tel:{ph}")],
                                    ];
                                    self.spawn_adb_action(ctx, format!("Call {ph}"), self.selected_device.clone(), cmds, false);
                                } else {
                                    self.status = "Invalid phone".to_string();
                                    self.log("Enter a valid phone number (7-15 digits, optional leading +).");
                                }
                            }
                            if ui.add_enabled(!is_busy, egui::Button::new(RichText::new("End Call").strong().color(Color32::WHITE)).fill(p.rose)).clicked() {
                                if self.selected_device.is_empty() {
                                    self.status = "No device".to_string();
                                    self.log("Select an online ADB device first.");
                                } else {
                                    self.spawn_adb_action(ctx, "ENDCALL", self.selected_device.clone(), vec![vec!["shell".into(), "input".into(), "keyevent".into(), "KEYCODE_ENDCALL".into()]], false);
                                }
                            }
                        });
                    });
                }
                Tab::Numbers => {
                    card_frame(&p).show(ui, |ui| {
                        ui.horizontal(|ui| {
                            if accent_btn(ui, "Open TXT...", p.sky).clicked() {
                                if let Some(path) = rfd::FileDialog::new().add_filter("Text", &["txt"]).pick_file() {
                                    match fs::read_to_string(&path) {
                                        Ok(txt) => {
                                            self.numbers_path = path.clone();
                                            self.numbers_text = txt;
                                            self.numbers_dirty = false;
                                            self.status = "Loaded file".to_string();
                                            self.log(format!("Loaded {}", path.display()));
                                        }
                                        Err(e) => {
                                            self.status = "Read error".to_string();
                                            self.log(format!("Failed reading {}: {e}", path.display()));
                                        }
                                    }
                                }
                            }
                            let save_lbl = format!(
                                "Save {}{}",
                                self.numbers_path.file_name().and_then(|n| n.to_str()).unwrap_or("numbers.txt"),
                                if self.numbers_dirty { " *" } else { "" }
                            );
                            if accent_btn(ui, &save_lbl, p.emerald).clicked() {
                                let res = (|| -> std::io::Result<()> {
                                    let parent = self
                                        .numbers_path
                                        .parent()
                                        .filter(|p| !p.as_os_str().is_empty())
                                        .unwrap_or_else(|| std::path::Path::new("."));
                                    fs::create_dir_all(parent)?;
                                    let mut tmp = tempfile::NamedTempFile::new_in(parent)?;
                                    tmp.write_all(self.numbers_text.as_bytes())?;
                                    let _ = tmp.as_file().sync_all();
                                    tmp.persist(&self.numbers_path).map_err(|pe| pe.error)?;
                                    Ok(())
                                })();
                                match res {
                                    Ok(()) => {
                                        self.numbers_dirty = false;
                                        self.status = "Saved file".to_string();
                                        self.log(format!("Saved {}", self.numbers_path.display()));
                                    }
                                    Err(e) => {
                                        self.status = "Save error".to_string();
                                        self.log(format!("Failed saving {}: {e}", self.numbers_path.display()));
                                    }
                                }
                            }
                            if accent_btn(ui, "Reload", p.indigo).clicked() {
                                match fs::read_to_string(&self.numbers_path) {
                                    Ok(txt) => {
                                        self.numbers_text = txt;
                                        self.numbers_dirty = false;
                                        self.status = "Reloaded".to_string();
                                    }
                                    Err(e) => {
                                        self.status = "Read error".to_string();
                                        self.log(format!("Reload failed (kept current text): {e}"));
                                    }
                                }
                            }
                        });
                        ui.add_space(6.0);
                        egui::ScrollArea::vertical().max_height(300.0).show(ui, |ui| {
                            if ui.add(egui::TextEdit::multiline(&mut self.numbers_text).desired_width(f32::INFINITY).desired_rows(16).code_editor()).changed() {
                                self.numbers_dirty = true;
                            }
                        });
                    });
                }
                Tab::Logs => {
                    card_frame(&p).show(ui, |ui| {
                        ui.horizontal(|ui| {
                            ui.label(RichText::new("Activity Log").size(14.0).strong().color(p.text));
                            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                if ui.button("Clear").clicked() { self.logs.clear(); }
                                if ui.button("Copy").clicked() {
                                    let joined = self.logs.iter().cloned().collect::<Vec<_>>().join("\n");
                                    match arboard::Clipboard::new().and_then(|mut cb| cb.set_text(joined)) {
                                        Ok(()) => self.status = "Logs copied".to_string(),
                                        Err(e) => self.status = format!("Copy failed: {e}"),
                                    }
                                }
                            });
                        });
                        egui::ScrollArea::vertical().stick_to_bottom(true).max_height(310.0).show(ui, |ui| {
                            for l in &self.logs { ui.monospace(l); }
                        });
                    });
                }
            }
        });
    }
}

fn main() -> eframe::Result<()> {
    let opts = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_inner_size([1140.0, 740.0]),
        ..Default::default()
    };
    eframe::run_native("Call Manager", opts, Box::new(|cc| {
        apply_theme(&cc.egui_ctx, false);
        Ok(Box::new(CallManagerApp::new(&cc.egui_ctx)))
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn test_helpers() {
        assert_eq!(normalize_address("192.168.1.5", 5555).unwrap(), "192.168.1.5:5555");
        assert_eq!(normalize_address("192.168.1.5:5556", 5555).unwrap(), "192.168.1.5:5556");
        assert!(normalize_address(":5555", 5555).is_err());
        assert!(normalize_address("192.168.1.5:", 5555).is_err());
        assert_eq!(normalize_phone("+91 98765-43210").as_deref(), Some("+919876543210"));
        assert_eq!(normalize_phone("++91+9876543210").as_deref(), Some("+919876543210"));
        assert_eq!(count_saved_numbers("# header\n9876543210\n\n9123456789\n"), 2);
    }
}
