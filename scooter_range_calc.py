import os
import json
import logging
import requests
from tkinter import *
from tkinter import ttk, messagebox, colorchooser

# Initialize basic logger to track network calls, payload parsing, and I/O faults
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

# Persistent storage file location in user home directory
CONFIG_FILE = os.path.join(os.path.expanduser("~"), "scooter_specs.json")


class ScooterDomainError(Exception):
    """Custom exception raised when input specs fall outside physical or safety limits."""
    pass


# ----------------------------------------------------
# Config & State Persistence
# ----------------------------------------------------

def load_settings():
    """Reads saved user preferences and hardware presets from disk.
    
    Falls back gracefully if the file is missing, corrupted, or locked.
    """
    if not os.path.exists(CONFIG_FILE):
        return {"presets": {}, "theme": {}, "geometry": "500x820"}
    
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as err:
        # Prevents app crash if the JSON got corrupted during a forced system shutdown
        logging.warning("Corrupted config file (%s). Falling back to defaults.", err)
        return {"presets": {}, "theme": {}, "geometry": "500x820"}
    except PermissionError as err:
        # Handles strict OS-level permissions errors (e.g., restricted file system policies)
        logging.error("Permission denied reading config: %s", err)
        return {"presets": {}, "theme": {}, "geometry": "500x820"}

def save_settings(data):
    """Persists current state (geometry, custom theme colors, saved presets) to JSON."""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except (PermissionError, OSError) as err:
        logging.error("Failed to write config file: %s", err)
        messagebox.showerror("Disk Error", "Unable to save configuration to local disk.")


# ----------------------------------------------------
# Real Domain Math: Voltage Sag, BMS Cutoff & Aerodynamics
# ----------------------------------------------------

def calculate_scooter_physics(volts, ah, wh_override, speed_units, weight_units, headwind_units, wheel_in, mode_mult):
    """Calculates effective range based on aerodynamic drag, mechanical friction, and battery sag.
    
    Returns a dict containing power draw, voltage sag, efficiency rates, and total range.
    """
    # 1. Electrical Capacity & BMS Protection Setup
    if wh_override > 0:
        total_wh = wh_override
    else:
        # Validate battery pack nominal voltage against typical ESC/BMS operating bounds (24V to 84V / 6S to 20S Li-ion)
        if volts < 24.0 or volts > 84.0:
            raise ScooterDomainError(f"Battery voltage ({volts}V) is outside safe controller limits (24V-84V).")
        total_wh = volts * ah

    # BMS safety margin: Scooter BMS boards enforce low-voltage cutoffs (LVC) to prevent cell damage.
    # We factor in ~90% usable depth-of-discharge (DOD) under continuous discharge.
    usable_wh = total_wh * 0.90

    # 2. Metric Standardizations
    is_imperial = unit_sys.get() == "imperial"
    speed_kmh = speed_units * 1.60934 if is_imperial else speed_units
    weight_kg = weight_units * 0.453592 if is_imperial else weight_units
    wind_kmh = headwind_units * 1.60934 if is_imperial else headwind_units

    # Physical boundaries validation
    if speed_kmh <= 0:
        raise ScooterDomainError("Target cruising speed must be greater than zero.")
    if weight_kg < 30 or weight_kg > 200:
        raise ScooterDomainError("Gross payload must be between 30kg and 200kg for stability safety.")

    # 3. Mechanical & Aerodynamic Drag Calculations
    # Rolling resistance coefficient scales inversely with wheel diameter: smaller pneumatic/solid pneumatic wheels
    # deformation losses increase significantly on rough pavement compared to 10"+ tires.
    rr_coeff = 0.015 * (10.0 / max(wheel_in, 6.0)) 
    
    # Rolling resistance force: F_rr = C_rr * m * g
    f_rolling = rr_coeff * weight_kg * 9.81
    
    # Aerodynamic drag force: F_drag = 0.5 * rho * CdA * v^2
    # Convert velocity to m/s for standard aerodynamic calculations
    v_air_ms = max(0.0, (speed_kmh + wind_kmh) / 3.6)
    v_ground_ms = speed_kmh / 3.6
    
    # Drag area (CdA) grows dynamically as rider payload/profile size increases
    cda = 0.42 + (weight_kg - 75.0) * 0.002
    f_drag = 0.5 * 1.225 * cda * (v_air_ms ** 2)

    # Mechanical power required at the hub motor output shaft
    p_mechanical = (f_rolling + f_drag) * v_ground_ms * mode_mult

    # 4. Motor Efficiency & Internal Resistance (IR) Sag Model
    # Higher current draw causes I^2 * R heat dissipation across the battery nickel strips and internal cells.
    estimated_current = p_mechanical / max(volts, 24.0)
    internal_resistance = 0.15  # Estimate ~150 mOhm average total pack resistance
    voltage_sag = estimated_current * internal_resistance
    
    # Drivetrain efficiency drops under heavy current load due to motor stator saturation and thermal throttling
    motor_eff = max(0.65, 0.88 - (estimated_current * 0.008))
    p_electrical = (p_mechanical / motor_eff) + (estimated_current ** 2 * internal_resistance)

    # 5. Final Range Calculations
    wh_per_km = p_electrical / speed_kmh
    dist_km = usable_wh / wh_per_km
    duration_hours = dist_km / speed_kmh

    return {
        "total_wh": total_wh,
        "p_draw": p_electrical,
        "wh_per_km": wh_per_km,
        "dist_km": dist_km,
        "hours": duration_hours,
        "sag": voltage_sag
    }


# ----------------------------------------------------
# UI Theme Handler
# ----------------------------------------------------

def apply_theme():
    """Applies configured font sizes, background colors, and button active states to all active widgets."""
    bg = current_theme.get("bg", "#f5f6f8")
    fg = current_theme.get("fg", "#1f2937")
    accent = current_theme.get("accent", "#2563eb")
    btn_bg = current_theme.get("btn_bg", "#e5e7eb")
    btn_fg = current_theme.get("btn_fg", "#1f2937")
    entry_bg = current_theme.get("entry_bg", "#ffffff")
    font_sz = int(current_theme.get("font_size", 9))

    root.configure(bg=bg)
    canvas.configure(bg=bg)
    inner_frame.configure(style="TFrame")
    style.theme_use("default")

    # Global styles setup across basic ttk components
    style.configure(".", background=bg, foreground=fg, font=("Segoe UI", font_sz))
    style.configure("TFrame", background=bg)
    style.configure("TLabelframe", background=bg, foreground=fg, borderwidth=1, relief="solid")
    style.configure("TLabelframe.Label", background=bg, foreground=accent, font=("Segoe UI", font_sz + 1, "bold"))
    style.configure("TLabel", background=bg, foreground=fg)
    style.configure("TRadiobutton", background=bg, foreground=fg)

    # Interactive state mappings for regular and primary action buttons
    style.configure("TButton", background=btn_bg, foreground=btn_fg, padding=(8, 4), borderwidth=0)
    style.map("TButton", background=[("active", accent), ("pressed", accent)], foreground=[("active", "#ffffff")])

    style.configure("Primary.TButton", background=accent, foreground="#ffffff", font=("Segoe UI", font_sz + 1, "bold"), padding=(10, 6))
    style.map("Primary.TButton", background=[("active", "#1d4ed8"), ("pressed", "#1e40af")], foreground=[("active", "#ffffff")])

    style.configure("TEntry", fieldbackground=entry_bg, foreground=fg, padding=4)
    style.configure("TCombobox", fieldbackground=entry_bg, foreground=fg, padding=4)

    # Secondary dialog styles
    style.configure("Pop.TLabel", background=bg, foreground=fg, font=("Segoe UI", 9))
    style.configure("PopHeader.TLabel", background=bg, foreground=fg, font=("Segoe UI", 10, "bold"))
    style.configure("Pop.TButton", background=btn_bg, foreground=btn_fg, font=("Segoe UI", 9), padding=4)
    style.configure("Pop.TCheckbutton", background=bg, foreground=fg, font=("Segoe UI", 9))

    # Dynamically scale custom highlight labels to match user font sizing choice
    lbl_status.config(font=("Segoe UI", max(7, font_sz - 1)))
    lbl_out_dist.config(font=("Segoe UI", font_sz + 3, "bold"), foreground=accent)


def set_dark_mode(is_dark):
    """Toggles theme dictionary values between light mode defaults and dark mode palettes."""
    if is_dark:
        current_theme.update({
            "bg": "#121212", "fg": "#e0e0e0", "accent": "#3b82f6",
            "btn_bg": "#2a2a2a", "btn_fg": "#ffffff", "entry_bg": "#1e1e1e",
            "dark_mode": True
        })
    else:
        current_theme.update({
            "bg": "#f5f6f8", "fg": "#1f2937", "accent": "#2563eb",
            "btn_bg": "#e5e7eb", "btn_fg": "#1f2937", "entry_bg": "#ffffff",
            "dark_mode": False
        })
    apply_theme()


def open_theme_popup():
    """Spawns a modal window allowing real-time customization of UI colors and typography scale."""
    pop = Toplevel(root)
    pop.title("UI Theme Settings")
    pop.configure(bg=current_theme.get("bg", "#f5f6f8"))
    pop.resizable(False, False)
    pop.transient(root)  # Keep on top of main window
    pop.grab_set()       # Block main window interaction until modal closes

    # Center popup window relative to main app frame
    root.update_idletasks()
    pw, ph = 320, 380
    pos_x = root.winfo_x() + int((root.winfo_width() - pw) / 2)
    pos_y = root.winfo_y() + int((root.winfo_height() - ph) / 2)
    pop.geometry("%dx%d+%d+%d" % (pw, ph, pos_x, pos_y))

    ttk.Label(pop, text="Appearance & Font Controls", style="PopHeader.TLabel").pack(pady=(12, 6))

    dark_var = BooleanVar(value=current_theme.get("dark_mode", False))
    ttk.Checkbutton(pop, text="Enable Dark Theme", variable=dark_var, command=lambda: set_dark_mode(dark_var.get()), style="Pop.TCheckbutton").pack(pady=4)

    box = ttk.Frame(pop, padding="12")
    box.pack(fill=BOTH, expand=True)

    def pick_color(key):
        """Opens native color picker modal and updates target property live."""
        c = colorchooser.askcolor(initialcolor=current_theme.get(key, "#ffffff"), parent=pop)
        if c[1]:
            current_theme[key] = c[1]
            apply_theme()

    ttk.Button(box, text="Window Background", command=lambda: pick_color("bg"), style="Pop.TButton").pack(fill=X, pady=2)
    ttk.Button(box, text="Text Color", command=lambda: pick_color("fg"), style="Pop.TButton").pack(fill=X, pady=2)
    ttk.Button(box, text="Input Box Background", command=lambda: pick_color("entry_bg"), style="Pop.TButton").pack(fill=X, pady=2)
    ttk.Button(box, text="Button Background", command=lambda: pick_color("btn_bg"), style="Pop.TButton").pack(fill=X, pady=2)
    ttk.Button(box, text="Button Text Color", command=lambda: pick_color("btn_fg"), style="Pop.TButton").pack(fill=X, pady=2)

    font_frame = ttk.Frame(box)
    font_frame.pack(fill=X, pady=(10, 0))
    ttk.Label(font_frame, text="Text Size Scale:", style="Pop.TLabel").pack(anchor=W, pady=(0, 2))

    s_frame = ttk.Frame(font_frame)
    s_frame.pack(fill=X)

    pop_scale = Scale(
        s_frame, from_=7, to=16, orient=HORIZONTAL, showvalue=False, resolution=1,
        command=lambda v: [current_theme.update({"font_size": int(round(float(v)))}), apply_theme()],
        bd=0, highlightthickness=0, bg=current_theme.get("bg", "#f5f6f8"), fg=current_theme.get("fg", "#1f2937")
    )
    pop_scale.set(current_theme.get("font_size", 9))
    pop_scale.pack(fill=X, expand=True)

    def close_and_save():
        """Flushes dynamic settings to JSON storage on exit."""
        cfg = load_settings()
        cfg["theme"] = current_theme
        save_settings(cfg)
        pop.destroy()

    ttk.Button(pop, text="Save & Close", command=close_and_save, style="Pop.TButton").pack(pady=(0, 12))


# ----------------------------------------------------
# Preset Management
# ----------------------------------------------------

def save_preset():
    """Stores current form inputs into local JSON under a designated profile key."""
    name = preset_combo.get().strip()
    if not name:
        messagebox.showwarning("Preset Error", "Please specify a label for this scooter configuration.")
        return

    cfg = load_settings()
    if "presets" not in cfg:
        cfg["presets"] = {}

    cfg["presets"][name] = {
        "volts": ent_volts.get().strip(),
        "ah": ent_ah.get().strip(),
        "wh": ent_wh.get().strip(),
        "wheels": ent_wheels.get().strip(),
        "speed": ent_speed.get().strip(),
        "weight": ent_weight.get().strip(),
        "city": ent_city.get().strip(),
        "unit": unit_sys.get()
    }

    save_settings(cfg)
    refresh_presets_dropdown()
    preset_combo.set(name)
    messagebox.showinfo("Saved", f"Hardware preset '{name}' saved to disk.")


def load_preset(e=None):
    """Populates input fields when a preset option is chosen from the Combobox dropdown."""
    name = preset_combo.get().strip()
    cfg = load_settings()
    presets = cfg.get("presets", {})

    if name in presets:
        d = presets[name]
        ent_volts.delete(0, END); ent_volts.insert(0, d.get("volts", ""))
        ent_ah.delete(0, END); ent_ah.insert(0, d.get("ah", ""))
        ent_wh.delete(0, END); ent_wh.insert(0, d.get("wh", ""))
        ent_wheels.delete(0, END); ent_wheels.insert(0, d.get("wheels", "10"))
        ent_speed.delete(0, END); ent_speed.insert(0, d.get("speed", ""))
        ent_weight.delete(0, END); ent_weight.insert(0, d.get("weight", ""))
        ent_city.delete(0, END); ent_city.insert(0, d.get("city", ""))

        if "unit" in d:
            unit_sys.set(d["unit"])
            update_unit_labels()


def delete_preset():
    """Removes the active preset entry from configuration file."""
    name = preset_combo.get().strip()
    cfg = load_settings()
    presets = cfg.get("presets", {})

    if name in presets:
        if messagebox.askyesno("Confirm Delete", f"Remove stored profile '{name}'?"):
            del cfg["presets"][name]
            save_settings(cfg)
            refresh_presets_dropdown()
            preset_combo.set("")


def refresh_presets_dropdown():
    """Updates Combobox values with all non-empty saved profile names from config."""
    cfg = load_settings()
    preset_combo["values"] = list(cfg.get("presets", {}).keys())


# ----------------------------------------------------
# Weather Integration & Calculation Handlers
# ----------------------------------------------------

def fetch_wind():
    """Queries Open-Meteo REST endpoints for real-time wind speeds based on target location."""
    city = ent_city.get().strip()
    if not city:
        messagebox.showwarning("Input Error", "Please enter a location name.")
        return

    try:
        # Step 1: Query Open-Meteo geocoding service to convert city string to lat/long coordinates
        geo_url = f"https://geocoding-api.open-meteo.com/v1/search?name={city}&count=1"
        geo_res = requests.get(geo_url, timeout=4)
        geo_res.raise_for_status()  # Catch HTTP status codes (e.g., 404, 500)
        geo_data = geo_res.json()

        if not geo_data.get("results"):
            messagebox.showerror("Location Error", f"Could not locate '{city}'. Check spelling.")
            return

        lat = geo_data["results"][0]["latitude"]
        lon = geo_data["results"][0]["longitude"]
        resolved_name = geo_data["results"][0]["name"]

        # Step 2: Fetch current surface wind velocity using retrieved GPS coordinates
        u_param = "&wind_speed_unit=mph" if unit_sys.get() == "imperial" else ""
        w_url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=wind_speed_10m{u_param}"
        w_res = requests.get(w_url, timeout=4)
        w_res.raise_for_status()
        w_data = w_res.json()

        wind_spd = w_data["current"]["wind_speed_10m"]
        spd_unit = "mph" if unit_sys.get() == "imperial" else "km/h"

        ent_wind.delete(0, END)
        ent_wind.insert(0, f"{wind_spd:.1f}")
        lbl_status.config(text=f"Live wind in {resolved_name}: {wind_spd:.1f} {spd_unit}")

    # Explicit exception handling for distinct connection failure modes:
    except requests.Timeout:
        logging.error("Weather API connection timed out.")
        messagebox.showerror("Network Timeout", "Open-Meteo weather server did not respond in time.")
    except requests.RequestException as req_err:
        logging.error("Network error fetching wind data: %s", req_err)
        messagebox.showerror("Network Error", "Unable to retrieve live wind telemetry.")
    except (KeyError, IndexError) as parse_err:
        logging.error("API response structure unexpected: %s", parse_err)
        messagebox.showerror("Data Error", "Received malformed weather telemetry.")


def apply_speed_mode(mode):
    """Sets standard target speed defaults and controller multipliers based on mode selection."""
    imp = unit_sys.get() == "imperial"
    # Mode dictionary maps: (Target Speed, Power/Draw Multiplier)
    mode_table = {
        "eco": (10 if imp else 15, 0.85),     # Restricted acceleration, extended range
        "drive": (15 if imp else 25, 1.00),   # Standard linear response
        "sport": (25 if imp else 40, 1.20)    # Maximum continuous output, high thermal loss
    }

    if mode in mode_table:
        spd, mult = mode_table[mode]
        mode_mult.set(mult)
        ent_speed.delete(0, END)
        ent_speed.insert(0, str(spd))


def update_unit_labels():
    """Updates all dynamic UI text labels when switching between Metric and Imperial unit systems."""
    imp = unit_sys.get() == "imperial"
    spd_unit = "mph" if imp else "km/h"
    wt_unit = "lbs" if imp else "kg"
    
    lbl_speed.config(text=f"Target Speed ({spd_unit}):")
    lbl_weight.config(text=f"Rider Payload ({wt_unit}):")
    lbl_wind.config(text=f"Headwind Vector ({spd_unit}):")
    
    btn_eco.config(text=f"Eco ({'10 mph' if imp else '15 km/h'})")
    btn_drive.config(text=f"Drive ({'15 mph' if imp else '25 km/h'})")
    btn_sport.config(text=f"Sport ({'25 mph' if imp else '40 km/h'})")


def execute_range_calculation():
    """Reads user inputs, triggers physics engine, and updates UI output labels with results."""
    try:
        # Extract numerical data from entry widgets
        v_raw = float(ent_volts.get().strip() or "0")
        ah_raw = float(ent_ah.get().strip() or "0")
        wh_raw = float(ent_wh.get().strip() or "0")
        spd_raw = float(ent_speed.get().strip() or "0")
        wt_raw = float(ent_weight.get().strip() or "0")
        wind_raw = float(ent_wind.get().strip() or "0")
        wheels_raw = float(ent_wheels.get().strip() or "10")

        # Run mathematical range calculations
        res = calculate_scooter_physics(
            volts=v_raw,
            ah=ah_raw,
            wh_override=wh_raw,
            speed_units=spd_raw,
            weight_units=wt_raw,
            headwind_units=wind_raw,
            wheel_in=wheels_raw,
            mode_mult=mode_mult.get()
        )

        imp = unit_sys.get() == "imperial"
        
        # Display results on interface
        lbl_out_wh.config(text=f"{res['total_wh']:.1f} Wh (Sag: -{res['sag']:.1f}V)")
        lbl_out_watts.config(text=f"{int(res['p_draw'])} W")

        if imp:
            lbl_out_dist.config(text=f"{res['dist_km'] * 0.621371:.1f} mi")
            lbl_out_rate.config(text=f"{res['wh_per_km'] * 1.60934:.1f} Wh/mi")
        else:
            lbl_out_dist.config(text=f"{res['dist_km']:.1f} km")
            lbl_out_rate.config(text=f"{res['wh_per_km']:.1f} Wh/km")

        h = int(res['hours'])
        m = int((res['hours'] % 1) * 60)
        lbl_out_time.config(text=f"{h}h {m}m")

    except ValueError:
        # Fired if string inputs cannot be converted to floats
        messagebox.showerror("Validation Error", "Numeric input required for volts, capacity, weight, and speed.")
    except ScooterDomainError as domain_err:
        # Fired when inputs pass type checking but violate hardware/safety parameters
        messagebox.showwarning("Safety / Limit Warning", str(domain_err))


def on_close():
    """Saves app window geometry state before exiting the event loop."""
    cfg = load_settings()
    cfg["geometry"] = root.geometry()
    save_settings(cfg)
    root.destroy()


# ----------------------------------------------------
# Main Application Window & Layout Construction
# ----------------------------------------------------

root = Tk()
root.title("Scooter Telemetry & Range Calculator")
root.minsize(380, 520)

style = ttk.Style()
cfg = load_settings()

# Apply window dimensions from previous session
root.geometry(cfg.get("geometry", "500x820"))
root.protocol("WM_DELETE_WINDOW", on_close)

# Theme configuration dictionary with defaults
current_theme = cfg.get("theme", {
    "bg": "#f5f6f8", "fg": "#1f2937", "accent": "#2563eb",
    "btn_bg": "#e5e7eb", "btn_fg": "#1f2937", "entry_bg": "#ffffff",
    "font_size": 9, "dark_mode": False
})

mode_mult = DoubleVar(value=1.0)
unit_sys = StringVar(value="metric")

# Build scrollable master frame to prevent widget clipping on small displays
main_wrap = ttk.Frame(root)
main_wrap.pack(fill=BOTH, expand=True)

canvas = Canvas(main_wrap, highlightthickness=0)
sb = ttk.Scrollbar(main_wrap, orient=VERTICAL, command=canvas.yview)

inner_frame = ttk.Frame(canvas, padding="16")
win_id = canvas.create_window((0, 0), window=inner_frame, anchor="nw")

# Bind resize events to adjust canvas scrollable region dynamically
canvas.bind("<Configure>", lambda e: canvas.itemconfig(win_id, width=e.width))
inner_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

canvas.configure(yscrollcommand=sb.set)
canvas.pack(side=LEFT, fill=BOTH, expand=True)
sb.pack(side=RIGHT, fill=Y)

# Global mousewheel binding for scroll view navigation
canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"))

# Top Unit & Theme Bar Layout
top_frame = ttk.Frame(inner_frame)
top_frame.pack(fill=X, pady=(0, 10))

ttk.Radiobutton(top_frame, text="Metric (km/h)", value="metric", variable=unit_sys, command=update_unit_labels).pack(side=LEFT)
ttk.Radiobutton(top_frame, text="Imperial (mph)", value="imperial", variable=unit_sys, command=update_unit_labels).pack(side=LEFT, padx=12)
ttk.Button(top_frame, text="Customize UI", command=open_theme_popup).pack(side=RIGHT)

# Presets Management Panel
p_box = ttk.LabelFrame(inner_frame, text=" Stored Scooter Profiles ", padding="10")
p_box.pack(fill=X, pady=(0, 10))

preset_combo = ttk.Combobox(p_box, width=18)
preset_combo.pack(side=LEFT, padx=(0, 6))
preset_combo.bind("<<ComboboxSelected>>", load_preset)

ttk.Button(p_box, text="Save", command=save_preset, width=6).pack(side=LEFT, padx=3)
ttk.Button(p_box, text="Delete", command=delete_preset, width=6).pack(side=LEFT, padx=3)

# Power Modes Panel
m_box = ttk.LabelFrame(inner_frame, text=" Controller Power Profiles ", padding="10")
m_box.pack(fill=X, pady=(0, 10))

btn_eco = ttk.Button(m_box, text="Eco Mode", command=lambda: apply_speed_mode("eco"))
btn_eco.pack(side=LEFT, expand=True, fill=X, padx=3)
btn_drive = ttk.Button(m_box, text="Drive Mode", command=lambda: apply_speed_mode("drive"))
btn_drive.pack(side=LEFT, expand=True, fill=X, padx=3)
btn_sport = ttk.Button(m_box, text="Sport Mode", command=lambda: apply_speed_mode("sport"))
btn_sport.pack(side=LEFT, expand=True, fill=X, padx=3)

# Weather API Panel
w_box = ttk.LabelFrame(inner_frame, text=" Environmental Wind Telemetry ", padding="10")
w_box.pack(fill=X, pady=(0, 10))
w_box.columnconfigure(1, weight=1)

ttk.Label(w_box, text="Riding Location:").grid(row=0, column=0, sticky=W, pady=3)
ent_city = ttk.Entry(w_box, width=14)
ent_city.grid(row=0, column=1, sticky=EW, padx=8, pady=3)
ttk.Button(w_box, text="Fetch Weather", command=fetch_wind).grid(row=0, column=2, pady=3)

lbl_wind = ttk.Label(w_box, text="Headwind Vector (km/h):")
lbl_wind.grid(row=1, column=0, sticky=W, pady=3)
ent_wind = ttk.Entry(w_box, width=14, justify=RIGHT)
ent_wind.insert(0, "0")
ent_wind.grid(row=1, column=1, sticky=E, pady=3)

lbl_status = ttk.Label(w_box, text="Enter location to pull live Open-Meteo wind data.")
lbl_status.grid(row=2, column=0, columnspan=3, sticky=W, pady=(6, 0))

# Direct Layout construction for Battery & Hardware Input Specs
specs_box = ttk.LabelFrame(inner_frame, text=" Hardware & Battery Specifications ", padding="10")
specs_box.pack(fill=X, pady=(0, 10))
specs_box.columnconfigure(1, weight=1)

ttk.Label(specs_box, text="Battery Nominal Volts (V):").grid(row=0, column=0, sticky=W, pady=3)
ent_volts = ttk.Entry(specs_box, width=14, justify=RIGHT)
ent_volts.insert(0, "48")
ent_volts.grid(row=0, column=1, sticky=E, pady=3)

ttk.Label(specs_box, text="Capacity (Ah):").grid(row=1, column=0, sticky=W, pady=3)
ent_ah = ttk.Entry(specs_box, width=14, justify=RIGHT)
ent_ah.insert(0, "15")
ent_ah.grid(row=1, column=1, sticky=E, pady=3)

ttk.Label(specs_box, text="Direct Wh (Optional):").grid(row=2, column=0, sticky=W, pady=3)
ent_wh = ttk.Entry(specs_box, width=14, justify=RIGHT)
ent_wh.grid(row=2, column=1, sticky=E, pady=3)

ttk.Label(specs_box, text="Wheel Diameter (in):").grid(row=3, column=0, sticky=W, pady=3)
ent_wheels = ttk.Entry(specs_box, width=14, justify=RIGHT)
ent_wheels.insert(0, "10")
ent_wheels.grid(row=3, column=1, sticky=E, pady=3)

lbl_speed = ttk.Label(specs_box, text="Target Speed (km/h):")
lbl_speed.grid(row=4, column=0, sticky=W, pady=3)
ent_speed = ttk.Entry(specs_box, width=14, justify=RIGHT)
ent_speed.insert(0, "25")
ent_speed.grid(row=4, column=1, sticky=E, pady=3)

lbl_weight = ttk.Label(specs_box, text="Rider Payload (kg):")
lbl_weight.grid(row=5, column=0, sticky=W, pady=3)
ent_weight = ttk.Entry(specs_box, width=14, justify=RIGHT)
ent_weight.insert(0, "80")
ent_weight.grid(row=5, column=1, sticky=E, pady=3)

# Primary Compute Action Trigger
ttk.Button(inner_frame, text="Calculate Telemetry & Range", command=execute_range_calculation, style="Primary.TButton").pack(fill=X, pady=(2, 10))

# Direct Layout construction for Calculation Output Fields
res_box = ttk.LabelFrame(inner_frame, text=" Calculated Telemetry ", padding="10")
res_box.pack(fill=X)
res_box.columnconfigure(1, weight=1)

ttk.Label(res_box, text="Pack Usable Energy:").grid(row=0, column=0, sticky=W, pady=3)
lbl_out_wh = ttk.Label(res_box, text="-")
lbl_out_wh.grid(row=0, column=1, sticky=E, pady=3)

ttk.Label(res_box, text="Estimated Power Draw:").grid(row=1, column=0, sticky=W, pady=3)
lbl_out_watts = ttk.Label(res_box, text="-")
lbl_out_watts.grid(row=1, column=1, sticky=E, pady=3)

ttk.Label(res_box, text="Energy Efficiency:").grid(row=2, column=0, sticky=W, pady=3)
lbl_out_rate = ttk.Label(res_box, text="-")
lbl_out_rate.grid(row=2, column=1, sticky=E, pady=3)

ttk.Label(res_box, text="Continuous Runtime:").grid(row=3, column=0, sticky=W, pady=3)
lbl_out_time = ttk.Label(res_box, text="-")
lbl_out_time.grid(row=3, column=1, sticky=E, pady=3)

ttk.Label(res_box, text="Effective Range:").grid(row=4, column=0, sticky=W, pady=3)
lbl_out_dist = ttk.Label(res_box, text="-")
lbl_out_dist.grid(row=4, column=1, sticky=E, pady=3)

# Initial execution triggers on launch
refresh_presets_dropdown()
apply_theme()
update_unit_labels()

root.mainloop()