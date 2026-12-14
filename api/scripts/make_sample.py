"""Writes the sample manual that the shipped questions are about.

The compressor is invented. Some facts are only drawn, never written (pages 4 and 9), so a
question about them can only be answered when pictures are read.

Run from `api/`:  uv run python -m scripts.make_sample
"""

import io
from datetime import UTC, datetime
from pathlib import Path

from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
# public/ so that the web app can offer it with one click
OUT = ROOT / "web" / "public" / "samples" / "dc20-compressor-manual.pdf"


def air_circuit() -> Image.Image:
    image, draw, font = _canvas()
    draw.line((150, 450, 1250, 450), fill="black", width=10)  # the air line
    draw.rectangle((520, 560, 900, 760), outline="black", width=8)  # tank
    draw.line((710, 450, 710, 560), fill="black", width=10)
    draw.text((670, 640), "TANK", fill="black", font=font)
    for x, label, caption in (
        (170, "F2", "INTAKE FILTER"),
        (520, "M", "MOTOR AND PUMP"),
        (870, "G1", "GAUGE"),
        (1180, "V3", "SUPPLY VALVE"),
    ):
        draw.ellipse((x - 70, 380, x + 70, 520), fill="white", outline="black", width=8)
        draw.text((x - 22, 432), label, fill="black", font=font)
        draw.text((x - 120, 290), caption, fill="black", font=font)
    draw.line((710, 760, 710, 830), fill="black", width=10)
    draw.ellipse((650, 800, 770, 890), fill="white", outline="black", width=8)
    draw.text((688, 825), "D1", fill="black", font=font)
    draw.text((800, 825), "DRAIN", fill="black", font=font)
    return image


def control_panel() -> Image.Image:
    image, draw, font = _canvas()
    draw.rectangle((100, 120, 1300, 780), outline="black", width=10)
    for x, colour, label, caption in (
        (320, "red", "H1", "OVERHEAT"),
        (650, "gold", "H2", "SERVICE DUE"),
        (980, "green", "H3", "READY"),
    ):
        draw.ellipse((x - 80, 250, x + 80, 410), fill=colour, outline="black", width=6)
        draw.text((x - 22, 190), label, fill="black", font=font)
        draw.text((x - 90, 440), caption, fill="black", font=font)
    draw.rectangle((550, 570, 750, 690), fill="red", outline="black", width=6)
    draw.text((605, 612), "STOP", fill="white", font=font)
    draw.text((790, 612), "S1", fill="black", font=font)
    return image


def _canvas() -> tuple[Image.Image, ImageDraw.ImageDraw, ImageFont.FreeTypeFont]:
    image = Image.new("RGB", (1400, 900), "white")
    return image, ImageDraw.Draw(image), ImageFont.load_default(size=36)  # type: ignore[return-value]


# (title, paragraphs, table rows or None, drawing or None): one page each
PAGES = [
    (
        "DC-20 Workshop Compressor - Service Manual",
        [
            "This manual covers installation, safe use and maintenance of the DC-20, a belt-driven "
            "piston compressor for small workshops. The DC-20 is a fictional product made up to "
            "demonstrate DocLens.",
            "Technical data: motor power 2.2 kW. Tank volume 100 litres. Maximum working pressure "
            "10 bar. Free air delivery 320 litres per minute. Power supply 400 V, three-phase. "
            "Weight 86 kg.",
        ],
        None,
        None,
    ),
    (
        "1. Safety",
        [
            "Before any service work, switch off the compressor at the main switch, close supply "
            "valve V3, and open drain valve D1 until gauge G1 reads 0 bar. The positions of these "
            "parts are shown in Figure 1.",
            "Never remove the belt guard while the compressor is running. The safety valve opens "
            "at 11 bar. It is sealed at the factory and must not be adjusted.",
            "Do not use the DC-20 to supply breathing air.",
        ],
        None,
        None,
    ),
    (
        "2. Installation",
        [
            "Place the compressor on a level, solid floor. Keep at least 50 cm of free space "
            "between the compressor and any wall so that cooling air can flow.",
            "The ambient temperature must stay between 5 and 40 degrees Celsius.",
            "Connect the compressor with a power cable of at least 2.5 mm2 cross section, "
            "protected by a 16 A fuse. A qualified electrician must check the direction of "
            "rotation at the first start.",
        ],
        None,
        None,
    ),
    (
        "3. Air circuit",
        ["Figure 1. Air circuit of the DC-20. The letters are used throughout this manual."],
        None,
        air_circuit,
    ),
    (
        "4. Maintenance schedule",
        ["Intervals are in operating hours. Keep a record of every service."],
        [
            ("Interval", "Work"),
            ("Every day", "Drain the condensate from the tank"),
            ("Every 100 hours", "Clean the intake filter element"),
            ("Every 500 hours", "Replace the intake filter element and check the belt tension"),
            ("Every 1000 hours", "Change the compressor oil"),
            ("Every 2000 hours", "Have the tank and the safety valve inspected"),
        ],
        None,
    ),
    (
        "5. Changing the oil",
        [
            "Use compressor oil of grade ISO VG 100. The crankcase holds 0.6 litres.",
            "1. Carry out the steps in the Safety section.",
            "2. Let the pump cool for 30 minutes.",
            "3. Place a tray under the drain plug on the left side of the crankcase "
            "and remove the plug.",
            "4. Refit the plug with a new sealing washer.",
            "5. Fill with new oil up to the middle mark of the sight glass.",
            "6. Run the compressor for two minutes and check the level again.",
        ],
        None,
        None,
    ),
    (
        "6. Belt tension",
        [
            "Carry out the steps in the Safety section, then remove the belt guard.",
            "Press the belt midway between the two pulleys with a force of about 4 kg. A correctly "
            "tensioned belt moves 10 mm.",
            "To adjust, loosen the four motor mounting bolts, slide the motor, tighten the bolts "
            "and check the deflection again. Refit the belt guard before starting.",
        ],
        None,
        None,
    ),
    (
        "7. Troubleshooting",
        ["Find the symptom in the table. If the fault remains, call an authorised service agent."],
        [
            ("Symptom", "Possible cause and remedy"),
            (
                "Motor does not start",
                "No power, or the thermal overload has tripped. Wait five minutes and press the "
                "red reset button on the motor.",
            ),
            (
                "Pressure builds up slowly",
                "Dirty intake filter, leaking fittings or worn piston rings",
            ),
            ("Oil in the compressed air", "Too much oil in the crankcase or worn piston rings"),
            (
                "Safety valve opens",
                "The pressure switch is faulty. Do not adjust the valve. Call service.",
            ),
        ],
        None,
    ),
    (
        "8. Control panel",
        ["Figure 2. Control panel. The meaning of each lamp is marked in the drawing."],
        None,
        control_panel,
    ),
    (
        "9. Warranty and storage",
        [
            "The warranty lasts 24 months or 2000 operating hours, whichever comes first. Wear "
            "parts such as filter elements, belts and seals are not covered.",
            "Before long storage, drain the tank completely, cover the intake filter and keep the "
            "compressor in a dry place.",
        ],
        None,
        None,
    ),
]


def build(out: Path = OUT) -> Path:
    pdf = FPDF()
    pdf.set_creation_date(datetime(2026, 12, 1, tzinfo=UTC))  # same bytes on every run
    for title, paragraphs, rows, drawing in PAGES:
        pdf.add_page()
        pdf.set_font("Helvetica", style="B", size=15)
        pdf.multi_cell(0, 9, title, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", size=11)
        for paragraph in paragraphs:
            pdf.ln(3)
            pdf.multi_cell(0, 6, paragraph, new_x="LMARGIN", new_y="NEXT")
        if rows:
            pdf.ln(3)
            with pdf.table(col_widths=(1, 3), text_align="LEFT") as table:
                for row in rows:
                    table.row(row)
        if drawing:
            buffer = io.BytesIO()
            drawing().save(buffer, format="PNG")
            pdf.ln(6)
            pdf.image(buffer, w=pdf.epw)
    out.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(out))
    return out


if __name__ == "__main__":
    print(build())
