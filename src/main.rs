#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use chrono::Local;
use eframe::egui;
use std::fs;
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::Command;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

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

fn run_adb(serial: &str, args: &[&str]) -> Result<String, String> {
    let mut cmd = Command::new("adb");
    if !serial.trim().is_empty() {
        cmd.args(["-s", serial.trim()]);
    }
    cmd.args(args).creation_flags(CREATE_NO_WINDOW);
    let out = cmd.output().map_err(|e| format!("adb failed: {e}"))?;
    if out.status.success() {
        Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
    } else {
        Err(String::from_utf8_lossy(&out.stderr).trim().to_string())
    }
}

fn normalize_address(addr: &str, default_port: u16) -> String {
    let t = addr.trim();
    if t.is_empty() || t.contains(':') {
        t.to_string()
    } else {
        format!("{t}:{default_port}")
    }
}

fn normalize_phone(raw: &str) -> String {
    raw.chars().filter(|c| c.is_ascii_digit() || *c == '+').collect()
}

#[derive(PartialEq)]
enum Tab {
    Devices,
    Dialer,
    Numbers,
    Logs,
}

struct CallManagerApp {
    root: PathBuf,
    tab: Tab,
    devices: Vec<String>,
    selected_device: String,
    wifi_addr: String,
    phone_input: String,
    volume: u32,
    keep_awake: bool,
    numbers_text: String,
    logs: Vec<String>,
    status: String,
}

impl CallManagerApp {
    fn new() -> Self {
        let root = app_dir();
        let numbers_text = fs::read_to_string(root.join("numbers.txt")).unwrap_or_default();
        let mut app = Self {
            root,
            tab: Tab::Devices,
            devices: Vec::new(),
            selected_device: String::new(),
            wifi_addr: String::new(),
            phone_input: String::new(),
            volume: 80,
            keep_awake: true,
            numbers_text,
            logs: Vec::new(),
            status: "Ready".to_string(),
        };
        app.log("Call Manager (Native Rust) started");
        app.refresh_devices();
        app
    }

    fn log(&mut self, msg: impl Into<String>) {
        let ts = Local::now().format("%H:%M:%S");
        self.logs.push(format!("[{ts}] {}", msg.into()));
        if self.logs.len() > 300 {
            self.logs.remove(0);
        }
    }

    fn refresh_devices(&mut self) {
        match run_adb("", &["devices", "-l"]) {
            Ok(out) => {
                self.devices = out
                    .lines()
                    .filter(|l| !l.trim().is_empty() && !l.starts_with("List of") && !l.starts_with('*'))
                    .filter_map(|l| l.split_whitespace().next().map(|s| s.to_string()))
                    .collect();
                if self.selected_device.is_empty() {
                    if let Some(d) = self.devices.first() {
                        self.selected_device = d.clone();
                    }
                }
                self.status = format!("{} device(s)", self.devices.len());
                self.log(format!("Devices: {:?}", self.devices));
            }
            Err(e) => {
                self.status = "ADB error".to_string();
                self.log(e);
            }
        }
    }
}

impl eframe::App for CallManagerApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        egui::TopBottomPanel::top("top").show(ctx, |ui| {
            ui.horizontal(|ui| {
                ui.heading("Call Manager");
                ui.separator();
                ui.selectable_value(&mut self.tab, Tab::Devices, "Devices");
                ui.selectable_value(&mut self.tab, Tab::Dialer, "Dialer");
                ui.selectable_value(&mut self.tab, Tab::Numbers, "Numbers");
                ui.selectable_value(&mut self.tab, Tab::Logs, "Logs");
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    ui.label(egui::RichText::new(&self.status).strong().color(egui::Color32::from_rgb(16, 198, 138)));
                });
            });
        });

        egui::CentralPanel::default().show(ctx, |ui| match self.tab {
            Tab::Devices => {
                ui.horizontal(|ui| {
                    if ui.button("Refresh Devices").clicked() {
                        self.refresh_devices();
                    }
                    if ui.button("Restart ADB Server").clicked() {
                        let _ = run_adb("", &["kill-server"]);
                        let _ = run_adb("", &["start-server"]);
                        self.log("ADB server restarted");
                        self.refresh_devices();
                    }
                });
                ui.separator();
                ui.horizontal(|ui| {
                    ui.label("Wi-Fi ADB IP:");
                    ui.text_edit_singleline(&mut self.wifi_addr);
                    if ui.button("Connect").clicked() {
                        let norm = normalize_address(&self.wifi_addr, 5555);
                        match run_adb("", &["connect", &norm]) {
                            Ok(o) => {
                                self.status = o.clone();
                                self.log(o);
                                self.refresh_devices();
                            }
                            Err(e) => self.log(e),
                        }
                    }
                });
                ui.separator();
                for d in self.devices.clone() {
                    ui.horizontal(|ui| {
                        ui.selectable_value(&mut self.selected_device, d.clone(), &d);
                        if ui.button("Keep Awake On").clicked() {
                            let _ = run_adb(&d, &["shell", "svc", "power", "stayon", "true"]);
                            self.log(format!("{d}: stayon=true"));
                        }
                        if ui.button("End Call").clicked() {
                            let _ = run_adb(&d, &["shell", "input", "keyevent", "KEYCODE_ENDCALL"]);
                            self.log(format!("{d}: ENDCALL sent"));
                        }
                    });
                }
            }
            Tab::Dialer => {
                ui.horizontal(|ui| {
                    ui.label("Device:");
                    egui::ComboBox::from_id_salt("cm_dev")
                        .selected_text(if self.selected_device.is_empty() { "(none)" } else { &self.selected_device })
                        .show_ui(ui, |ui| {
                            for d in &self.devices {
                                ui.selectable_value(&mut self.selected_device, d.clone(), d);
                            }
                        });
                });
                ui.horizontal(|ui| {
                    ui.label("Phone:");
                    ui.text_edit_singleline(&mut self.phone_input);
                });
                ui.add(egui::Slider::new(&mut self.volume, 0..=100).text("Call Volume %"));
                ui.checkbox(&mut self.keep_awake, "Keep device awake");
                ui.horizontal(|ui| {
                    if ui.button("Call Number").clicked() {
                        let p = normalize_phone(&self.phone_input);
                        let s = self.selected_device.clone();
                        let tel = format!("tel:{p}");
                        match run_adb(&s, &["shell", "am", "start", "-a", "android.intent.action.CALL", "-d", &tel]) {
                            Ok(o) => {
                                self.status = format!("Calling {p}");
                                self.log(format!("{s}: call {p} -> {o}"));
                            }
                            Err(e) => self.log(e),
                        }
                    }
                    if ui.button("End Call").clicked() {
                        let s = self.selected_device.clone();
                        let _ = run_adb(&s, &["shell", "input", "keyevent", "KEYCODE_ENDCALL"]);
                        self.status = "Ended call".to_string();
                        self.log(format!("{s}: ENDCALL"));
                    }
                });
            }
            Tab::Numbers => {
                ui.horizontal(|ui| {
                    if ui.button("Save numbers.txt").clicked() {
                        if fs::write(self.root.join("numbers.txt"), &self.numbers_text).is_ok() {
                            self.status = "Saved numbers.txt".to_string();
                            self.log("Saved numbers.txt");
                        }
                    }
                    if ui.button("Reload").clicked() {
                        self.numbers_text = fs::read_to_string(self.root.join("numbers.txt")).unwrap_or_default();
                    }
                });
                egui::ScrollArea::vertical().show(ui, |ui| {
                    ui.add(egui::TextEdit::multiline(&mut self.numbers_text).desired_width(f32::INFINITY).desired_rows(26).code_editor());
                });
            }
            Tab::Logs => {
                egui::ScrollArea::vertical().show(ui, |ui| {
                    for l in &self.logs {
                        ui.monospace(l);
                    }
                });
            }
        });
    }
}

fn main() -> eframe::Result<()> {
    let opts = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_inner_size([1120.0, 720.0]),
        ..Default::default()
    };
    eframe::run_native(
        "Call Manager (Rust)",
        opts,
        Box::new(|cc| {
            cc.egui_ctx.set_visuals(egui::Visuals::dark());
            Ok(Box::new(CallManagerApp::new()))
        }),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_helpers() {
        assert_eq!(normalize_address("192.168.1.5", 5555), "192.168.1.5:5555");
        assert_eq!(normalize_address("192.168.1.5:5556", 5555), "192.168.1.5:5556");
        assert_eq!(normalize_phone("+91 98765-43210"), "+919876543210");
    }
}
