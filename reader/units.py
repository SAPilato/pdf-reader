"""Units of measurement. Used to say them well, and to never skip them."""
from __future__ import annotations

# unit: (one, many)
UNITS = {
    "mm": ("millimeter", "millimeters"),
    "cm": ("centimeter", "centimeters"),
    "m": ("meter", "meters"),
    "km": ("kilometer", "kilometers"),
    "µm": ("micrometer", "micrometers"),
    "um": ("micrometer", "micrometers"),
    "nm": ("nanometer", "nanometers"),
    "kg": ("kilogram", "kilograms"),
    "g": ("gram", "grams"),
    "mg": ("milligram", "milligrams"),
    "µg": ("microgram", "micrograms"),
    "ng": ("nanogram", "nanograms"),
    "l": ("liter", "liters"),
    "ml": ("milliliter", "milliliters"),
    "mL": ("milliliter", "milliliters"),
    "µl": ("microliter", "microliters"),
    "µL": ("microliter", "microliters"),
    "s": ("second", "seconds"),
    "ms": ("millisecond", "milliseconds"),
    "µs": ("microsecond", "microseconds"),
    "ns": ("nanosecond", "nanoseconds"),
    "min": ("minute", "minutes"),
    "h": ("hour", "hours"),
    "hr": ("hour", "hours"),
    "Hz": ("hertz", "hertz"),
    "kHz": ("kilohertz", "kilohertz"),
    "MHz": ("megahertz", "megahertz"),
    "GHz": ("gigahertz", "gigahertz"),
    "mV": ("millivolt", "millivolts"),
    "kV": ("kilovolt", "kilovolts"),
    "mA": ("milliamp", "milliamps"),
    "µA": ("microamp", "microamps"),
    "mW": ("milliwatt", "milliwatts"),
    "kW": ("kilowatt", "kilowatts"),
    "Pa": ("pascal", "pascals"),
    "kPa": ("kilopascal", "kilopascals"),
    "MPa": ("megapascal", "megapascals"),
    "GPa": ("gigapascal", "gigapascals"),
    "mM": ("millimolar", "millimolar"),
    "µM": ("micromolar", "micromolar"),
    "nM": ("nanomolar", "nanomolar"),
    "dB": ("decibel", "decibels"),
    "eV": ("electron volt", "electron volts"),
    "keV": ("kilo electron volt", "kilo electron volts"),
    "rpm": ("R P M", "R P M"),
    "wt%": ("weight percent", "weight percent"),
    "°C": ("degree Celsius", "degrees Celsius"),
    "°F": ("degree Fahrenheit", "degrees Fahrenheit"),
    "°": ("degree", "degrees"),
}
POWERS = {"2": "square", "²": "square", "3": "cubic", "³": "cubic"}

# Single capitals are units too ("12 V"), but are said as letters.
LETTER_UNITS = {"V", "W", "A", "K", "N", "J", "F", "T", "M", "C"}


# Units written out: "12 millimeters", "48 hours"
_NAMES = {name for names in UNITS.values() for name in names} | {
    "inch", "inches", "foot", "feet", "ft", "mile", "miles", "pound", "pounds", "lb", "lbs", "ounce",
    "ounces", "day", "days", "week", "weeks", "month", "months", "year", "years", "degree", "degrees",
    "volt", "volts", "amp", "amps", "watt", "watts", "kelvin", "newton", "newtons", "joule", "joules",
    "mol", "mole", "moles", "times", "sec", "mins", "hrs",
}


def is_unit(text: str) -> bool:
    """True for "mm", "mm²", "m/s" and "%", with or without punctuation."""
    text = text.strip("()[].,;:").replace("μ", "µ")
    if text in LETTER_UNITS or text in ("%", "percent") or text in _NAMES:
        return True
    for part in text.split("/"):
        part = part.rstrip("²³⁻¹23-−1") or part
        if part not in UNITS and part not in LETTER_UNITS:
            return False
    return bool(text)
