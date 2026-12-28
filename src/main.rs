#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod theme;

use chrono::Local;
use eframe::egui::{self, Color32, Margin, RichText, Stroke};
use std::fs;
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::Command;
use theme::{accent_btn, apply_theme, card_frame, header_bar, nav_pill, stat_card, Palette};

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
    if t.is_empty() || t.contains(':') { t.to_string() } else { format!("{t}:{default_port}") }
}

fn normalize_phone(raw: &str) -> String {
    raw.chars().filter(|c| c.is_ascii_digit() || *c == '+').collect()
}

#[derive(PartialEq)]
enum Tab { Devices, Dialer, Numbers, Logs }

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
    dark: bool,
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
            dark: false,
        };
        app.log("Call Manager (Native Rust) started");
        app.refresh_devices();
        app
    }
    fn log(&mut self, msg: impl Into<String>) {
        self.logs.push(format!("[{}] {}", Local::now().format("%H:%M:%S"), msg.into()));
        if self.logs.len() > 300 { self.logs.remove(0); }
    }
    fn refresh_devices(&mut self) {
        match run_adb("", &["devices", "-l"]) {
            Ok(out) => {
                self.devices = out.lines()
                    .filter(|l| !l.trim().is_empty() && !l.starts_with("List of") && !l.starts_with('*'))
                    .filter_map(|l| l.split_whitespace().next().map(|s| s.to_string()))
                    .collect();
                if self.selected_device.is_empty() {
                    if let Some(d) = self.devices.first() { self.selected_device = d.clone(); }
                }
                self.status = format!("{} device(s)", self.devices.len());
                self.log(format!("Devices: {:?}", self.devices));
            }
            Err(e) => { self.status = "ADB error".to_string(); self.log(e); }
        }
    }
}

impl eframe::App for CallManagerApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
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

        let p = Palette::new(self.dark);
        let num_count = self.numbers_text.lines().filter(|l| !l.trim().is_empty()).count();

        egui::CentralPanel::default().frame(egui::Frame::new().fill(p.bg).inner_margin(Margin::symmetric(14, 6))).show(ctx, |ui| {
            ui.horizontal(|ui| {
                stat_card(ui, &p, Color32::from_rgb(220, 252, 231), p.emerald, "D", &format!("{}", self.devices.len()), "ADB Devices");
                stat_card(ui, &p, Color32::from_rgb(224, 231, 255), p.indigo, "N", &format!("{num_count}"), "Saved Numbers");
                stat_card(ui, &p, Color32::from_rgb(224, 242, 254), p.sky, "V", &format!("{}%", self.volume), "Call Volume");
                stat_card(ui, &p, Color32::from_rgb(254, 243, 199), p.amber, "L", &format!("{}", self.logs.len()), "Logs");
            });
            ui.add_space(10.0);

            match self.tab {
                Tab::Devices => {
                    card_frame(&p).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal(|ui| {
                            if accent_btn(ui, "Refresh Devices", p.sky).clicked() { self.refresh_devices(); }
                            if accent_btn(ui, "Restart ADB Server", p.amber).clicked() {
                                let _ = run_adb("", &["kill-server"]);
                                let _ = run_adb("", &["start-server"]);
                                self.log("ADB server restarted");
                                self.refresh_devices();
                            }
                            ui.add_space(16.0);
                            ui.label(RichText::new("Wi-Fi ADB IP:").strong().color(p.muted));
                            ui.add(egui::TextEdit::singleline(&mut self.wifi_addr).desired_width(200.0).hint_text("192.168.0.105:5555"));
                            if accent_btn(ui, "Connect", p.indigo).clicked() {
                                let norm = normalize_address(&self.wifi_addr, 5555);
                                match run_adb("", &["connect", &norm]) {
                                    Ok(o) => { self.status = o.clone(); self.log(o); self.refresh_devices(); }
                                    Err(e) => self.log(e),
                                }
                            }
                        });
                    });
                    ui.add_space(10.0);
                    card_frame(&p).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.set_min_height(260.0);
                        ui.label(RichText::new("Connected Android Devices").size(14.0).strong().color(p.text));
                        if self.devices.is_empty() {
                            ui.label(RichText::new("No ADB devices detected. Connect via USB or Wi-Fi ADB above.").color(p.muted));
                        }
                        for d in self.devices.clone() {
                            ui.horizontal(|ui| {
                                let active = self.selected_device == d;
                                let bg = if active { p.indigo } else { p.card_alt };
                                let fg = if active { Color32::WHITE } else { p.text };
                                if ui.add(egui::Button::new(RichText::new(&d).strong().color(fg)).fill(bg).stroke(Stroke::new(1.0, p.border)).corner_radius(egui::CornerRadius::same(10))).clicked() {
                                    self.selected_device = d.clone();
                                }
                                if accent_btn(ui, "Keep Awake", p.emerald).clicked() {
                                    let _ = run_adb(&d, &["shell", "svc", "power", "stayon", "true"]);
                                    self.log(format!("{d}: stayon=true"));
                                }
                                if accent_btn(ui, "End Call", p.rose).clicked() {
                                    let _ = run_adb(&d, &["shell", "input", "keyevent", "KEYCODE_ENDCALL"]);
                                    self.log(format!("{d}: ENDCALL"));
                                }
                            });
                        }
                    });
                }
                Tab::Dialer => {
                    card_frame(&p).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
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
                        ui.add(egui::Slider::new(&mut self.volume, 0..=100).text("Call Volume %"));
                        ui.checkbox(&mut self.keep_awake, "Keep device awake during calls");
                        ui.add_space(6.0);
                        ui.horizontal(|ui| {
                            if accent_btn(ui, "Call Number", p.emerald).clicked() {
                                let ph = normalize_phone(&self.phone_input);
                                let s = self.selected_device.clone();
                                let tel = format!("tel:{ph}");
                                match run_adb(&s, &["shell", "am", "start", "-a", "android.intent.action.CALL", "-d", &tel]) {
                                    Ok(o) => { self.status = format!("Calling {ph}"); self.log(format!("{s}: call {ph} -> {o}")); }
                                    Err(e) => self.log(e),
                                }
                            }
                            if accent_btn(ui, "End Call", p.rose).clicked() {
                                let s = self.selected_device.clone();
                                let _ = run_adb(&s, &["shell", "input", "keyevent", "KEYCODE_ENDCALL"]);
                                self.status = "Ended call".to_string();
                                self.log(format!("{s}: ENDCALL"));
                            }
                        });
                    });
                }
                Tab::Numbers => {
                    card_frame(&p).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal(|ui| {
                            if accent_btn(ui, "Open TXT...", p.sky).clicked() {
                                if let Some(path) = rfd::FileDialog::new().add_filter("Text", &["txt"]).pick_file() {
                                    if let Ok(txt) = fs::read_to_string(&path) {
                                        self.numbers_text = txt;
                                        self.status = "Loaded file".to_string();
                                    }
                                }
                            }
                            if accent_btn(ui, "Save numbers.txt", p.emerald).clicked() {
                                if fs::write(self.root.join("numbers.txt"), &self.numbers_text).is_ok() {
                                    self.status = "Saved numbers.txt".to_string();
                                    self.log("Saved numbers.txt");
                                }
                            }
                            if accent_btn(ui, "Reload", p.indigo).clicked() {
                                self.numbers_text = fs::read_to_string(self.root.join("numbers.txt")).unwrap_or_default();
                            }
                        });
                        ui.add_space(6.0);
                        egui::ScrollArea::vertical().max_height(300.0).show(ui, |ui| {
                            ui.add(egui::TextEdit::multiline(&mut self.numbers_text).desired_width(f32::INFINITY).desired_rows(16).code_editor());
                        });
                    });
                }
                Tab::Logs => {
                    card_frame(&p).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal(|ui| {
                            ui.label(RichText::new("Activity Log").size(14.0).strong().color(p.text));
                            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                if ui.button("Clear").clicked() { self.logs.clear(); }
                                if ui.button("Copy").clicked() {
                                    if let Ok(mut cb) = arboard::Clipboard::new() { let _ = cb.set_text(self.logs.join("\n")); }
                                }
                            });
                        });
                        egui::ScrollArea::vertical().max_height(310.0).show(ui, |ui| {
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
        Ok(Box::new(CallManagerApp::new()))
    }))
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
