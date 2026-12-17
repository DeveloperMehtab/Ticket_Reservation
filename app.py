import os
import io
import hmac
import secrets
import sqlite3
import hashlib
import base64
from datetime import datetime, timedelta
from functools import wraps
import qrcode
from PIL import Image, ImageDraw, ImageFont
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, send_file

app = Flask(__name__)
app.secret_key = "gnit_cse_cinema_project_secret_key"
DB_PATH = os.path.join(os.path.dirname(__file__), "cinema.db")

XOR_KEY = "GNIT2027"


def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def encrypt_card(card_number: str) -> str:
    # Simple symmetric XOR + Base64 encryption for academic demonstration
    digits = "".join(ch for ch in card_number if ch.isdigit())
    xored = bytes(ord(c) ^ ord(XOR_KEY[i % len(XOR_KEY)]) for i, c in enumerate(digits))
    return base64.b64encode(xored).decode("utf-8")


def mask_card(card_number: str) -> str:
    digits = "".join(ch for ch in card_number if ch.isdigit())
    if len(digits) < 4:
        return "****"
    return "XXXX-XXXX-XXXX-" + digits[-4:]


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            age_group TEXT NOT NULL,
            location TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS screens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            total_seats INTEGER NOT NULL,
            online_quota_percent INTEGER NOT NULL DEFAULT 50
        );

        CREATE TABLE IF NOT EXISTS seat_classes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            screen_id INTEGER NOT NULL,
            class_name TEXT NOT NULL,
            fare REAL NOT NULL,
            total_class_seats INTEGER NOT NULL,
            online_seats INTEGER NOT NULL,
            row_prefix TEXT NOT NULL,
            FOREIGN KEY (screen_id) REFERENCES screens(id)
        );

        CREATE TABLE IF NOT EXISTS holidays (
            holiday_date TEXT PRIMARY KEY,
            title TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS shows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            movie_title TEXT NOT NULL,
            genre TEXT NOT NULL,
            language TEXT NOT NULL,
            duration TEXT NOT NULL,
            screen_id INTEGER NOT NULL,
            show_date TEXT NOT NULL,
            show_time TEXT NOT NULL,
            FOREIGN KEY (screen_id) REFERENCES screens(id)
        );

        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_ref TEXT UNIQUE NOT NULL,
            user_id INTEGER NOT NULL,
            show_id INTEGER NOT NULL,
            seats_json TEXT NOT NULL,
            delivery_mode TEXT NOT NULL,
            delivery_address TEXT,
            delivery_charge REAL NOT NULL,
            ticket_amount REAL NOT NULL,
            total_amount REAL NOT NULL,
            card_holder TEXT NOT NULL,
            card_masked TEXT NOT NULL,
            card_encrypted TEXT NOT NULL,
            booked_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (show_id) REFERENCES shows(id)
        );

        CREATE TABLE IF NOT EXISTS booked_seats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            show_id INTEGER NOT NULL,
            seat_code TEXT NOT NULL,
            class_name TEXT NOT NULL,
            booking_id INTEGER NOT NULL,
            UNIQUE(show_id, seat_code),
            FOREIGN KEY (show_id) REFERENCES shows(id),
            FOREIGN KEY (booking_id) REFERENCES bookings(id)
        );

        CREATE TABLE IF NOT EXISTS email_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipient_email TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            sent_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS staff_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'Gate Staff',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id TEXT UNIQUE NOT NULL,
            booking_id INTEGER NOT NULL,
            booking_ref TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            booked_seat_id INTEGER,
            seat_code TEXT NOT NULL,
            seat_class TEXT NOT NULL,
            ticket_price REAL NOT NULL,
            verification_token_hash TEXT NOT NULL,
            qr_image_base64 TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'VALID',
            generated_at TEXT NOT NULL,
            checked_in_at TEXT,
            checked_in_by TEXT,
            UNIQUE(booking_id, seat_code),
            FOREIGN KEY (booking_id) REFERENCES bookings(id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (booked_seat_id) REFERENCES booked_seats(id)
        );
        """
    )

    # Seed screens if empty (5 Screens, 3 Classes each, 50% Online Quota)
    cur.execute("SELECT COUNT(*) FROM screens")
    if cur.fetchone()[0] == 0:
        for i in range(1, 6):
            cur.execute(
                "INSERT INTO screens (name, total_seats, online_quota_percent) VALUES (?, ?, ?)",
                (f"Screen {i}", 60, 50),
            )
            screen_id = cur.lastrowid
            # 60 total seats per screen: 12 Platinum (6 online), 24 Gold (12 online), 24 Silver (12 online) = 30 online seats (50%)
            classes = [
                ("Platinum", 400.0, 12, 6, "P"),
                ("Gold", 250.0, 24, 12, "G"),
                ("Silver", 150.0, 24, 12, "S"),
            ]
            for cname, fare, tot, online, prefix in classes:
                cur.execute(
                    """
                    INSERT INTO seat_classes (screen_id, class_name, fare, total_class_seats, online_seats, row_prefix)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (screen_id, cname, fare, tot, online, prefix),
                )

    # Seed holidays & shows across a rolling 14-day window from today
    cur.execute("SELECT COUNT(*) FROM shows")
    if cur.fetchone()[0] == 0:
        today = datetime.now().date()
        # Add sample public/national holidays within the 14-day window
        sample_holidays = [
            (today + timedelta(days=3), "State Foundation Holiday"),
            (today + timedelta(days=7), "National Cultural Holiday"),
            (today + timedelta(days=12), "Public Bank Holiday"),
        ]
        for hdate, htitle in sample_holidays:
            cur.execute(
                "INSERT OR IGNORE INTO holidays (holiday_date, title) VALUES (?, ?)",
                (hdate.isoformat(), htitle),
            )

        movies = [
            ("Interstellar Odyssey", "Sci-Fi / Adventure", "English", "2h 28m"),
            ("Kolkata Express", "Drama / Thriller", "Bengali", "2h 12m"),
            ("Midnight Firewall", "Cyber Thriller", "Hindi", "2h 05m"),
            ("The Last Algorithm", "Mystery", "English", "1h 58m"),
            ("Monsoon Rhapsody", "Romance / Musical", "Hindi", "2h 18m"),
        ]
        timings = ["10:30 AM", "02:15 PM", "06:30 PM", "09:45 PM"]

        for day_offset in range(0, 14):
            sdate = (today + timedelta(days=day_offset)).isoformat()
            for idx, (mtitle, genre, lang, dur) in enumerate(movies):
                screen_id = (idx % 5) + 1
                stime = timings[(day_offset + idx) % len(timings)]
                cur.execute(
                    """
                    INSERT INTO shows (movie_title, genre, language, duration, screen_id, show_date, show_time)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (mtitle, genre, lang, dur, screen_id, sdate, stime),
                )

    # Seed default cinema gate staff account if empty (for entry verification)
    cur.execute("SELECT COUNT(*) FROM staff_users")
    if cur.fetchone()[0] == 0:
        cur.execute(
            """
            INSERT INTO staff_users (username, full_name, password_hash, role, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                "staff",
                "Cinema Gate Verifier",
                hash_password("staff123"),
                "Entry Verification Staff",
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )

    conn.commit()
    conn.close()


# Ensure new tables exist even when imported by WSGI / Flask test client
init_db()


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in first to access the reservation system.", "warning")
            return redirect(url_for("index"))
        return f(*args, **kwargs)

    return decorated


def staff_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("is_staff") or not session.get("staff_id"):
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "status": "UNAUTHORIZED", "message": "Staff authentication required."}), 401
            flash("Staff authentication required to access the Entry Verification Portal.", "warning")
            return redirect(url_for("staff_login"))
        return f(*args, **kwargs)

    return decorated


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_qr_base64(payload: str) -> str:
    """Generate a high-contrast PNG QR code encoded as Base64 for DB persistence."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=4,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def create_tickets_for_booking(conn, booking_id: int, booking_ref: str, user_id: int, seat_items: list):
    """
    Generate one unique ticket and QR code per booked seat inside the active transaction.
    Skips safely if a ticket already exists for (booking_id, seat_code) to prevent duplicates.
    """
    cur = conn.cursor()
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    created_tickets = []

    for booked_seat_id, seat_code, seat_class, ticket_price in seat_items:
        existing = cur.execute(
            "SELECT ticket_id FROM tickets WHERE booking_id = ? AND seat_code = ?",
            (booking_id, seat_code),
        ).fetchone()
        if existing:
            created_tickets.append(existing["ticket_id"])
            continue

        # Generate unpredictable ticket ID and verification token
        while True:
            candidate_id = f"TKT-{secrets.token_hex(4).upper()}-{seat_code}"
            collision = cur.execute("SELECT 1 FROM tickets WHERE ticket_id = ?", (candidate_id,)).fetchone()
            if not collision:
                ticket_id = candidate_id
                break

        raw_token = secrets.token_urlsafe(24)
        token_hash = hash_token(raw_token)
        # Store only verification reference in QR (never personal info, password, or card details)
        qr_payload = f"CINEVERIFY|{ticket_id}|{raw_token}"
        qr_b64 = generate_qr_base64(qr_payload)

        cur.execute(
            """
            INSERT INTO tickets (
                ticket_id, booking_id, booking_ref, user_id, booked_seat_id,
                seat_code, seat_class, ticket_price, verification_token_hash,
                qr_image_base64, status, generated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'VALID', ?)
            """,
            (
                ticket_id,
                booking_id,
                booking_ref,
                user_id,
                booked_seat_id,
                seat_code,
                seat_class,
                float(ticket_price),
                token_hash,
                qr_b64,
                generated_at,
            ),
        )
        created_tickets.append(ticket_id)

    return created_tickets


def load_font(size: int, bold: bool = False):
    """Load a clean TrueType font when available, falling back to Pillow's default font."""
    candidates = (
        ["arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"]
        if bold
        else ["arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"]
    )
    for name in candidates:
        for base_dir in ("", "C:\\Windows\\Fonts\\", "/usr/share/fonts/truetype/dejavu/"):
            try:
                return ImageFont.truetype(os.path.join(base_dir, name), size)
            except OSError:
                continue
    return ImageFont.load_default()


def build_ticket_pdf(ticket_row) -> io.BytesIO:
    """Render a clean printable single-ticket PDF using the exact stored QR code."""
    width, height = 1240, 620
    canvas = Image.new("RGB", (width, height), "#ffffff")
    draw = ImageDraw.Draw(canvas)

    font_title = load_font(32, bold=True)
    font_sub = load_font(18, bold=False)
    font_label = load_font(16, bold=True)
    font_val = load_font(22, bold=True)
    font_small = load_font(15, bold=False)

    # Outer border & cinema red header stripe
    draw.rectangle([20, 20, width - 20, height - 20], outline="#1e293b", width=3)
    draw.rectangle([20, 20, width - 20, 105], fill="#b91c1c")
    draw.text((48, 42), "CINERESERVE MULTIPLEX  |  DIGITAL ADMISSION TICKET", fill="#ffffff", font=font_title)

    # Perforated vertical divider before QR stub
    stub_x = 840
    for y in range(120, height - 35, 18):
        draw.line([(stub_x, y), (stub_x, min(y + 10, height - 35))], fill="#94a3b8", width=2)

    # Left section: Movie & booking details
    draw.text((48, 130), "MOVIE / SHOW", fill="#64748b", font=font_label)
    draw.text((48, 154), str(ticket_row["movie_title"]), fill="#0f172a", font=font_title)
    draw.text((48, 196), f"{ticket_row['screen_name']}  •  {ticket_row['language']}  •  {ticket_row['duration']}", fill="#475569", font=font_sub)

    details = [
        ("TICKET ID", ticket_row["ticket_id"], 48, 250),
        ("BOOKING REF", ticket_row["booking_ref"], 450, 250),
        ("CUSTOMER", ticket_row["customer_name"], 48, 335),
        ("STATUS", ticket_row["status"], 450, 335),
        ("SHOW DATE & TIME", f"{ticket_row['show_date']}  |  {ticket_row['show_time']}", 48, 420),
        ("SEAT & CLASS", f"{ticket_row['seat_code']} ({ticket_row['seat_class']})", 450, 420),
        ("TICKET PRICE", f"INR {int(ticket_row['ticket_price'])}", 48, 505),
        ("TOTAL BOOKING", f"INR {int(ticket_row['total_amount'])} ({ticket_row['delivery_mode']})", 450, 505),
    ]
    for lbl, val, x, y in details:
        draw.text((x, y), lbl, fill="#64748b", font=font_label)
        draw.text((x, y + 22), str(val), fill="#0f172a", font=font_val)

    # Right stub: Exact stored QR code
    qr_bytes = base64.b64decode(ticket_row["qr_image_base64"])
    qr_img = Image.open(io.BytesIO(qr_bytes)).convert("RGB").resize((290, 290), Image.NEAREST)
    qr_x = stub_x + (width - 20 - stub_x - 290) // 2
    canvas.paste(qr_img, (qr_x, 145))

    draw.text((stub_x + 55, 455), "SCAN AT CINEMA ENTRY", fill="#b91c1c", font=font_label)
    draw.text((stub_x + 48, 485), str(ticket_row["ticket_id"]), fill="#0f172a", font=font_sub)
    draw.text((stub_x + 55, 520), "Valid for single entry only", fill="#64748b", font=font_small)

    pdf_buf = io.BytesIO()
    canvas.save(pdf_buf, format="PDF", resolution=150.0)
    pdf_buf.seek(0)
    return pdf_buf


def log_email(conn, recipient, subject, body):
    conn.execute(
        "INSERT INTO email_logs (recipient_email, subject, body, sent_at) VALUES (?, ?, ?, ?)",
        (recipient, subject, body, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )


@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return render_template("index.html")


@app.route("/login", methods=["POST"])
def login():
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")

    conn = get_db()
    user = conn.execute(
        "SELECT * FROM users WHERE email = ? AND password_hash = ?",
        (email, hash_password(password)),
    ).fetchone()
    conn.close()

    if user:
        session["user_id"] = user["id"]
        session["user_name"] = user["full_name"]
        session["user_email"] = user["email"]
        flash(f"Welcome back, {user['full_name']}!", "success")
        return redirect(url_for("dashboard"))

    flash("Invalid Email ID or Password. Please try again or create a new login.", "danger")
    return redirect(url_for("index"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        age_group = request.form.get("age_group", "18-25")
        location = request.form.get("location", "").strip()
        password = request.form.get("password", "")

        if not full_name or not email or not password or not location:
            flash("All fields are required to create a new account.", "danger")
            return redirect(url_for("register"))

        conn = get_db()
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            conn.close()
            flash("An account with this email already exists. Please log in.", "warning")
            return redirect(url_for("index"))

        conn.execute(
            """
            INSERT INTO users (full_name, email, age_group, location, password_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (full_name, email, age_group, location, hash_password(password), datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )

        email_body = (
            f"Hello {full_name},\n\n"
            f"Your Cinema Multiplex Reservation account has been created.\n"
            f"Login ID: {email}\n"
            f"Password: {password}\n\n"
            f"Please keep these credentials safe."
        )
        log_email(conn, email, "Welcome! Your Cinema Reservation Login Credentials", email_body)
        conn.commit()
        conn.close()

        flash("Account created! Your Login ID and Password have been sent to your email (see Email Logs).", "success")
        return redirect(url_for("index"))

    return render_template("register.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))


@app.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current_pw = request.form.get("current_password", "")
        new_pw = request.form.get("new_password", "")
        confirm_pw = request.form.get("confirm_password", "")

        if len(new_pw) < 4:
            flash("New password must be at least 4 characters long.", "danger")
            return redirect(url_for("change_password"))
        if new_pw != confirm_pw:
            flash("New password and confirm password do not match.", "danger")
            return redirect(url_for("change_password"))

        conn = get_db()
        user = conn.execute(
            "SELECT * FROM users WHERE id = ? AND password_hash = ?",
            (session["user_id"], hash_password(current_pw)),
        ).fetchone()
        if not user:
            conn.close()
            flash("Current password is incorrect.", "danger")
            return redirect(url_for("change_password"))

        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(new_pw), session["user_id"]),
        )
        conn.commit()
        conn.close()
        flash("Password updated successfully!", "success")
        return redirect(url_for("dashboard"))

    return render_template("change_password.html")


@app.route("/dashboard")
@login_required
def dashboard():
    today = datetime.now().date()
    max_date = today + timedelta(days=13)
    selected_date = request.args.get("date", "")
    movie_query = request.args.get("q", "").strip()

    conn = get_db()
    holidays_rows = conn.execute("SELECT * FROM holidays").fetchall()
    holidays_map = {r["holiday_date"]: r["title"] for r in holidays_rows}

    # Build 14-day calendar strip
    calendar_days = []
    for offset in range(14):
        d = today + timedelta(days=offset)
        d_str = d.isoformat()
        calendar_days.append(
            {
                "date": d_str,
                "day_name": d.strftime("%a"),
                "day_num": d.strftime("%d %b"),
                "days_ahead": offset,
                "bookable": offset >= 2,
                "holiday": holidays_map.get(d_str),
            }
        )

    query = """
        SELECT s.*, sc.name AS screen_name, sc.total_seats, sc.online_quota_percent
        FROM shows s
        JOIN screens sc ON s.screen_id = sc.id
        WHERE s.show_date >= ? AND s.show_date <= ?
    """
    params = [today.isoformat(), max_date.isoformat()]

    if selected_date:
        query += " AND s.show_date = ?"
        params.append(selected_date)
    if movie_query:
        query += " AND (s.movie_title LIKE ? OR s.genre LIKE ? OR s.language LIKE ?)"
        like_q = f"%{movie_query}%"
        params.extend([like_q, like_q, like_q])

    query += " ORDER BY s.show_date ASC, s.show_time ASC"
    shows_raw = conn.execute(query, params).fetchall()

    shows = []
    for row in shows_raw:
        sdate_obj = datetime.strptime(row["show_date"], "%Y-%m-%d").date()
        days_ahead = (sdate_obj - today).days
        booked_count = conn.execute(
            "SELECT COUNT(*) FROM booked_seats WHERE show_id = ?", (row["id"],)
        ).fetchone()[0]
        online_capacity = int(row["total_seats"] * (row["online_quota_percent"] / 100.0))
        shows.append(
            {
                **dict(row),
                "days_ahead": days_ahead,
                "is_bookable": days_ahead >= 2,
                "holiday": holidays_map.get(row["show_date"]),
                "online_available": max(0, online_capacity - booked_count),
                "online_capacity": online_capacity,
            }
        )

    conn.close()
    return render_template(
        "dashboard.html",
        calendar_days=calendar_days,
        shows=shows,
        selected_date=selected_date,
        movie_query=movie_query,
    )


@app.route("/book/<int:show_id>", methods=["GET", "POST"])
@login_required
def book_show(show_id):
    today = datetime.now().date()
    conn = get_db()
    show = conn.execute(
        """
        SELECT s.*, sc.name AS screen_name, sc.total_seats, sc.online_quota_percent
        FROM shows s
        JOIN screens sc ON s.screen_id = sc.id
        WHERE s.id = ?
        """,
        (show_id,),
    ).fetchone()

    if not show:
        conn.close()
        flash("Show not found.", "danger")
        return redirect(url_for("dashboard"))

    sdate_obj = datetime.strptime(show["show_date"], "%Y-%m-%d").date()
    days_ahead = (sdate_obj - today).days
    if days_ahead < 2 or days_ahead > 13:
        conn.close()
        flash("Rule Violation: Online reservations are only allowed between 2 days and 14 days in advance.", "danger")
        return redirect(url_for("dashboard"))

    classes = conn.execute(
        "SELECT * FROM seat_classes WHERE screen_id = ? ORDER BY fare DESC",
        (show["screen_id"],),
    ).fetchall()

    booked_rows = conn.execute(
        "SELECT seat_code FROM booked_seats WHERE show_id = ?", (show_id,)
    ).fetchall()
    booked_set = {r["seat_code"] for r in booked_rows}

    # Build seat map per class (only 50% online quota seats are open for online booking)
    seat_groups = []
    seat_lookup = {}
    for c in classes:
        seats = []
        for idx in range(1, c["online_seats"] + 1):
            code = f"{c['row_prefix']}{idx}"
            is_booked = code in booked_set
            seats.append({"code": code, "booked": is_booked})
            seat_lookup[code] = {"class_name": c["class_name"], "fare": c["fare"], "booked": is_booked}
        seat_groups.append(
            {
                "class_name": c["class_name"],
                "fare": c["fare"],
                "total_class_seats": c["total_class_seats"],
                "online_seats": c["online_seats"],
                "seats": seats,
            }
        )

    if request.method == "POST":
        selected_seats = list(dict.fromkeys(request.form.getlist("seats")))
        delivery_mode = request.form.get("delivery_mode", "counter")
        delivery_address = request.form.get("delivery_address", "").strip()
        card_holder = request.form.get("card_holder", "").strip()
        card_number = request.form.get("card_number", "").strip()
        card_expiry = request.form.get("card_expiry", "").strip()
        card_cvv = request.form.get("card_cvv", "").strip()

        if not selected_seats:
            conn.close()
            flash("Please select at least one seat.", "danger")
            return redirect(url_for("book_show", show_id=show_id))

        if delivery_mode == "courier" and not delivery_address:
            conn.close()
            flash("Please enter a postal address for courier delivery.", "danger")
            return redirect(url_for("book_show", show_id=show_id))

        if not card_holder or len("".join(ch for ch in card_number if ch.isdigit())) < 12 or not card_expiry or len(card_cvv) < 3:
            conn.close()
            flash("Please provide valid credit card details.", "danger")
            return redirect(url_for("book_show", show_id=show_id))

        ticket_amount = 0.0
        seat_details = []
        for scode in selected_seats:
            info = seat_lookup.get(scode)
            if not info or info["booked"]:
                conn.close()
                flash(f"Seat {scode} is no longer available. Please choose again.", "danger")
                return redirect(url_for("book_show", show_id=show_id))
            ticket_amount += info["fare"]
            seat_details.append(f"{scode} ({info['class_name']} - ₹{int(info['fare'])})")

        delivery_charge = 50.0 if delivery_mode == "courier" else 0.0
        total_amount = ticket_amount + delivery_charge
        booking_ref = f"BK{datetime.now().strftime('%y%m%d%H%M%S')}{secrets.token_hex(2).upper()}"

        try:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            cur.execute(
                """
                INSERT INTO bookings (
                    booking_ref, user_id, show_id, seats_json, delivery_mode,
                    delivery_address, delivery_charge, ticket_amount, total_amount,
                    card_holder, card_masked, card_encrypted, booked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    booking_ref,
                    session["user_id"],
                    show_id,
                    ", ".join(seat_details),
                    "Courier Delivery" if delivery_mode == "courier" else "Counter Collection",
                    delivery_address if delivery_mode == "courier" else "Multiplex Box Office Counter",
                    delivery_charge,
                    ticket_amount,
                    total_amount,
                    card_holder,
                    mask_card(card_number),
                    encrypt_card(card_number),
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            booking_id = cur.lastrowid

            seat_items = []
            for scode in selected_seats:
                cur.execute(
                    "INSERT INTO booked_seats (show_id, seat_code, class_name, booking_id) VALUES (?, ?, ?, ?)",
                    (show_id, scode, seat_lookup[scode]["class_name"], booking_id),
                )
                seat_items.append(
                    (
                        cur.lastrowid,
                        scode,
                        seat_lookup[scode]["class_name"],
                        seat_lookup[scode]["fare"],
                    )
                )

            # Generate unique digital QR tickets only inside confirmed booking transaction
            created_ticket_ids = create_tickets_for_booking(
                conn, booking_id, booking_ref, session["user_id"], seat_items
            )

            email_body = (
                f"Dear {session['user_name']},\n\n"
                f"Your ticket reservation is CONFIRMED!\n"
                f"Booking Reference: {booking_ref}\n"
                f"Movie: {show['movie_title']} ({show['screen_name']})\n"
                f"Date & Time: {show['show_date']} at {show['show_time']}\n"
                f"Seats: {', '.join(seat_details)}\n"
                f"Digital Ticket IDs: {', '.join(created_ticket_ids)}\n"
                f"Transfer Mode: {'Courier Delivery (+₹50)' if delivery_mode == 'courier' else 'Counter Collection (Free)'}\n"
                f"Total Paid: ₹{int(total_amount)} ({mask_card(card_number)})\n\n"
                f"Thank you for booking with GNIT Multiplex!"
            )
            log_email(conn, session["user_email"], f"Ticket Confirmation - {booking_ref}", email_body)
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            conn.close()
            flash("One or more selected seats were just reserved by someone else. Please pick available seats.", "danger")
            return redirect(url_for("book_show", show_id=show_id))
        except Exception:
            conn.rollback()
            conn.close()
            flash("Booking could not be completed due to a ticket generation error. Please try again.", "danger")
            return redirect(url_for("book_show", show_id=show_id))

        conn.close()
        flash(f"Reservation Confirmed ({booking_ref})! Digital QR tickets generated & email sent to {session['user_email']}.", "success")
        return redirect(url_for("booking_confirmation", booking_ref=booking_ref))

    conn.close()
    return render_template("book.html", show=show, seat_groups=seat_groups)


@app.route("/my-bookings")
@login_required
def my_bookings():
    conn = get_db()
    bookings = conn.execute(
        """
        SELECT b.*, s.movie_title, s.show_date, s.show_time, sc.name AS screen_name,
               (SELECT COUNT(*) FROM tickets t WHERE t.booking_id = b.id) AS ticket_count
        FROM bookings b
        JOIN shows s ON b.show_id = s.id
        JOIN screens sc ON s.screen_id = sc.id
        WHERE b.user_id = ?
        ORDER BY b.id DESC
        """,
        (session["user_id"],),
    ).fetchall()
    conn.close()
    return render_template("my_bookings.html", bookings=bookings)


@app.route("/booking-confirmation/<booking_ref>")
@login_required
def booking_confirmation(booking_ref):
    conn = get_db()
    booking = conn.execute(
        """
        SELECT b.*, s.movie_title, s.genre, s.language, s.duration, s.show_date, s.show_time,
               sc.name AS screen_name, u.full_name AS customer_name
        FROM bookings b
        JOIN shows s ON b.show_id = s.id
        JOIN screens sc ON s.screen_id = sc.id
        JOIN users u ON b.user_id = u.id
        WHERE b.booking_ref = ?
        """,
        (booking_ref,),
    ).fetchone()

    if not booking:
        conn.close()
        flash("Booking reference not found.", "danger")
        return redirect(url_for("my_tickets"))

    if booking["user_id"] != session["user_id"]:
        conn.close()
        flash("Access denied: You can only view tickets belonging to your own account.", "danger")
        return redirect(url_for("my_tickets"))

    tickets = conn.execute(
        """
        SELECT * FROM tickets
        WHERE booking_id = ? AND user_id = ?
        ORDER BY id ASC
        """,
        (booking["id"], session["user_id"]),
    ).fetchall()
    conn.close()

    return render_template("ticket_confirmation.html", booking=booking, tickets=tickets)


@app.route("/my-tickets")
@login_required
def my_tickets():
    conn = get_db()
    tickets = conn.execute(
        """
        SELECT t.*, b.total_amount, b.delivery_mode, b.booked_at,
               s.movie_title, s.genre, s.language, s.duration, s.show_date, s.show_time,
               sc.name AS screen_name, u.full_name AS customer_name
        FROM tickets t
        JOIN bookings b ON t.booking_id = b.id
        JOIN shows s ON b.show_id = s.id
        JOIN screens sc ON s.screen_id = sc.id
        JOIN users u ON t.user_id = u.id
        WHERE t.user_id = ?
        ORDER BY t.id DESC
        """,
        (session["user_id"],),
    ).fetchall()

    legacy_bookings = conn.execute(
        """
        SELECT b.booking_ref, s.movie_title, s.show_date, s.show_time
        FROM bookings b
        JOIN shows s ON b.show_id = s.id
        WHERE b.user_id = ?
          AND NOT EXISTS (SELECT 1 FROM tickets t WHERE t.booking_id = b.id)
        ORDER BY b.id DESC
        """,
        (session["user_id"],),
    ).fetchall()
    conn.close()

    return render_template("my_tickets.html", tickets=tickets, legacy_bookings=legacy_bookings)


def fetch_owned_ticket(conn, ticket_id: str, user_id: int):
    """Fetch a single ticket with full show/booking/customer info and check ownership."""
    ticket = conn.execute(
        """
        SELECT t.*, b.total_amount, b.ticket_amount, b.delivery_charge, b.delivery_mode,
               b.delivery_address, b.booked_at,
               s.movie_title, s.genre, s.language, s.duration, s.show_date, s.show_time,
               sc.name AS screen_name, u.full_name AS customer_name
        FROM tickets t
        JOIN bookings b ON t.booking_id = b.id
        JOIN shows s ON b.show_id = s.id
        JOIN screens sc ON s.screen_id = sc.id
        JOIN users u ON t.user_id = u.id
        WHERE t.ticket_id = ?
        """,
        (ticket_id,),
    ).fetchone()
    if not ticket:
        return None, "not_found"
    if ticket["user_id"] != user_id:
        return None, "forbidden"
    return ticket, None


@app.route("/ticket/<ticket_id>")
@login_required
def view_ticket(ticket_id):
    conn = get_db()
    ticket, err = fetch_owned_ticket(conn, ticket_id, session["user_id"])
    conn.close()

    if err == "not_found":
        flash("Ticket not found.", "danger")
        return redirect(url_for("my_tickets"))
    if err == "forbidden":
        flash("Access denied: You cannot access another customer's ticket.", "danger")
        return redirect(url_for("my_tickets"))

    auto_print = request.args.get("print") == "1"
    return render_template("ticket_view.html", ticket=ticket, auto_print=auto_print)


@app.route("/ticket/<ticket_id>/pdf")
@login_required
def download_ticket_pdf(ticket_id):
    conn = get_db()
    ticket, err = fetch_owned_ticket(conn, ticket_id, session["user_id"])
    conn.close()

    if err == "not_found":
        flash("Ticket not found.", "danger")
        return redirect(url_for("my_tickets"))
    if err == "forbidden":
        flash("Access denied: You cannot download another customer's ticket.", "danger")
        return redirect(url_for("my_tickets"))

    try:
        pdf_buf = build_ticket_pdf(ticket)
        return send_file(
            pdf_buf,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"{ticket['ticket_id']}.pdf",
        )
    except Exception:
        flash("Unable to generate PDF ticket right now. Please use the Print Ticket button instead.", "warning")
        return redirect(url_for("view_ticket", ticket_id=ticket_id))


# ---------------- STAFF / ADMIN ENTRY VERIFICATION ----------------


@app.route("/admin/login", methods=["GET", "POST"])
def staff_login():
    if session.get("is_staff"):
        return redirect(url_for("admin_ticket_verification"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        conn = get_db()
        staff = conn.execute(
            "SELECT * FROM staff_users WHERE username = ? AND password_hash = ?",
            (username, hash_password(password)),
        ).fetchone()
        conn.close()

        if staff:
            session["is_staff"] = True
            session["staff_id"] = staff["id"]
            session["staff_username"] = staff["username"]
            session["staff_name"] = staff["full_name"]
            flash(f"Staff gate session started for {staff['full_name']}.", "success")
            return redirect(url_for("admin_ticket_verification"))

        flash("Invalid staff username or password.", "danger")
        return redirect(url_for("staff_login"))

    return render_template("admin_login.html")


@app.route("/admin/logout")
def staff_logout():
    for key in ("is_staff", "staff_id", "staff_username", "staff_name"):
        session.pop(key, None)
    flash("Staff verification session ended.", "info")
    return redirect(url_for("staff_login"))


@app.route("/admin/ticket-verification")
@staff_required
def admin_ticket_verification():
    conn = get_db()
    recent_checkins = conn.execute(
        """
        SELECT t.ticket_id, t.booking_ref, t.seat_code, t.seat_class, t.status,
               t.checked_in_at, t.checked_in_by,
               u.full_name AS customer_name, s.movie_title, sc.name AS screen_name
        FROM tickets t
        JOIN bookings b ON t.booking_id = b.id
        JOIN users u ON t.user_id = u.id
        JOIN shows s ON b.show_id = s.id
        JOIN screens sc ON s.screen_id = sc.id
        WHERE t.checked_in_at IS NOT NULL
        ORDER BY t.checked_in_at DESC
        LIMIT 10
        """
    ).fetchall()
    conn.close()
    return render_template("admin_verify.html", recent_checkins=recent_checkins)


def evaluate_ticket_reference(conn, raw_input: str):
    """
    Validate a scanned QR reference ('CINEVERIFY|<ticket_id>|<token>') or manual Ticket ID
    against the database. Never trusts QR contents without DB + hash verification.
    """
    cleaned = (raw_input or "").strip()
    if not cleaned:
        return {
            "ok": False,
            "state": "INVALID",
            "message": "INVALID TICKET - ENTRY DENIED",
            "detail": "No QR code or Ticket ID was provided.",
        }

    is_qr_payload = "|" in cleaned
    provided_token = None
    if is_qr_payload:
        parts = cleaned.split("|")
        if len(parts) != 3 or parts[0] != "CINEVERIFY" or not parts[1] or not parts[2]:
            return {
                "ok": False,
                "state": "INVALID",
                "message": "INVALID TICKET - ENTRY DENIED",
                "detail": "Unrecognized or tampered QR verification format.",
            }
        ticket_id = parts[1].strip()
        provided_token = parts[2].strip()
        verification_mode = "QR Cryptographic Token"
    else:
        ticket_id = cleaned.upper()
        verification_mode = "Manual Ticket ID Lookup"

    row = conn.execute(
        """
        SELECT t.*, b.booking_ref AS joined_booking_ref, b.booked_at,
               u.full_name AS customer_name,
               s.movie_title, s.show_date, s.show_time, sc.name AS screen_name
        FROM tickets t
        JOIN bookings b ON t.booking_id = b.id
        JOIN users u ON t.user_id = u.id
        JOIN shows s ON b.show_id = s.id
        JOIN screens sc ON s.screen_id = sc.id
        WHERE t.ticket_id = ?
        """,
        (ticket_id,),
    ).fetchone()

    if not row:
        return {
            "ok": False,
            "state": "INVALID",
            "message": "INVALID TICKET - ENTRY DENIED",
            "detail": "No matching confirmed ticket record was found in the database.",
        }

    if is_qr_payload:
        provided_hash = hash_token(provided_token)
        if not hmac.compare_digest(row["verification_token_hash"], provided_hash):
            return {
                "ok": False,
                "state": "INVALID",
                "message": "INVALID TICKET - ENTRY DENIED",
                "detail": "QR verification token did not match the stored security hash.",
            }

    ticket_info = {
        "ticket_id": row["ticket_id"],
        "booking_ref": row["joined_booking_ref"],
        "customer_name": row["customer_name"],
        "movie_title": row["movie_title"],
        "screen_name": row["screen_name"],
        "seat_code": row["seat_code"],
        "seat_class": row["seat_class"],
        "show_date": row["show_date"],
        "show_time": row["show_time"],
        "ticket_price": int(row["ticket_price"]),
        "status": row["status"],
        "checked_in_at": row["checked_in_at"],
        "checked_in_by": row["checked_in_by"],
        "verification_mode": verification_mode,
    }

    if row["status"] == "CANCELLED":
        return {
            "ok": False,
            "state": "CANCELLED",
            "message": "THIS TICKET HAS BEEN CANCELLED - ENTRY DENIED",
            "detail": "This ticket was cancelled and cannot be used for admission.",
            "ticket": ticket_info,
        }

    if row["status"] == "USED":
        return {
            "ok": False,
            "state": "USED",
            "message": "TICKET ALREADY USED - ENTRY DENIED",
            "detail": f"Already checked in at {row['checked_in_at'] or 'earlier'}",
            "ticket": ticket_info,
        }

    if row["status"] != "VALID":
        return {
            "ok": False,
            "state": "INVALID",
            "message": "INVALID TICKET - ENTRY DENIED",
            "detail": "Ticket status is not valid for admission.",
            "ticket": ticket_info,
        }

    return {
        "ok": True,
        "state": "VALID",
        "message": "VALID TICKET - ENTRY APPROVED",
        "detail": "Ticket verified against database. Confirm below to mark as USED.",
        "ticket": ticket_info,
    }


@app.route("/api/admin/verify-ticket", methods=["POST"])
@staff_required
def api_verify_ticket():
    data = request.get_json(silent=True) or {}
    qr_data = data.get("qr_data", "")

    conn = get_db()
    try:
        result = evaluate_ticket_reference(conn, qr_data)
        return jsonify(result), 200
    except sqlite3.Error:
        return jsonify({
            "ok": False,
            "state": "ERROR",
            "message": "DATABASE ERROR",
            "detail": "Unable to verify ticket due to a database error.",
        }), 500
    finally:
        conn.close()


@app.route("/api/admin/checkin-ticket", methods=["POST"])
@staff_required
def api_checkin_ticket():
    data = request.get_json(silent=True) or {}
    qr_data = (data.get("qr_data") or "").strip()
    ticket_id = (data.get("ticket_id") or "").strip()

    lookup_input = qr_data if qr_data else ticket_id
    if not lookup_input:
        return jsonify({
            "ok": False,
            "state": "INVALID",
            "message": "INVALID TICKET - ENTRY DENIED",
            "detail": "Missing ticket reference for check-in.",
        }), 400

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        check_result = evaluate_ticket_reference(conn, lookup_input)
        if check_result["state"] != "VALID":
            conn.rollback()
            status_code = 409 if check_result["state"] in ("USED", "CANCELLED") else 404
            return jsonify(check_result), status_code

        target_ticket_id = check_result["ticket"]["ticket_id"]
        checkin_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        staff_user = session.get("staff_username", "staff")

        # Atomic conditional update guarantees simultaneous scans cannot accept the same ticket twice
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE tickets
            SET status = 'USED', checked_in_at = ?, checked_in_by = ?
            WHERE ticket_id = ? AND status = 'VALID'
            """,
            (checkin_time, staff_user, target_ticket_id),
        )

        if cur.rowcount != 1:
            conn.rollback()
            latest = conn.execute(
                "SELECT status, checked_in_at FROM tickets WHERE ticket_id = ?",
                (target_ticket_id,),
            ).fetchone()
            if latest and latest["status"] == "CANCELLED":
                return jsonify({
                    "ok": False,
                    "state": "CANCELLED",
                    "message": "THIS TICKET HAS BEEN CANCELLED - ENTRY DENIED",
                    "detail": "Ticket was cancelled before entry confirmation.",
                }), 409
            return jsonify({
                "ok": False,
                "state": "USED",
                "message": "TICKET ALREADY USED - ENTRY DENIED",
                "detail": f"Already checked in at {(latest['checked_in_at'] if latest else '') or 'earlier'}.",
            }), 409

        conn.commit()
        check_result["ticket"]["status"] = "USED"
        check_result["ticket"]["checked_in_at"] = checkin_time
        check_result["ticket"]["checked_in_by"] = staff_user
        return jsonify({
            "ok": True,
            "state": "CHECKED_IN",
            "message": "ENTRY CONFIRMED - TICKET MARKED AS USED",
            "detail": f"Checked in at {checkin_time} by {staff_user}.",
            "ticket": check_result["ticket"],
        }), 200
    except sqlite3.Error:
        conn.rollback()
        return jsonify({
            "ok": False,
            "state": "ERROR",
            "message": "DATABASE ERROR",
            "detail": "Check-in could not be completed due to a database error.",
        }), 500
    finally:
        conn.close()


@app.errorhandler(sqlite3.Error)
def handle_sqlite_error(err):
    if request.path.startswith("/api/"):
        return jsonify({
            "ok": False,
            "state": "ERROR",
            "message": "DATABASE CONNECTION ERROR",
            "detail": "Could not complete database operation. Please try again.",
        }), 500
    flash("A database error occurred while processing your request. Please try again.", "danger")
    return redirect(url_for("index"))


@app.route("/emails")
@login_required
def email_logs():
    conn = get_db()
    logs = conn.execute(
        "SELECT * FROM email_logs WHERE recipient_email = ? ORDER BY id DESC",
        (session["user_email"],),
    ).fetchall()
    conn.close()
    return render_template("emails.html", logs=logs)


@app.route("/help")
def help_page():
    faqs = [
        ("How many screens and seat classes are available?", "Our multiplex has 5 screens (Screen 1 to Screen 5). Every screen offers 3 classes: Platinum (₹400), Gold (₹250), and Silver (₹150)."),
        ("Why are only half of the seats shown online?", "Per cinema reservation policy, 50% of total seats in each class are reserved for online booking and the remaining 50% are held for walk-in counter sales."),
        ("How far in advance can I book tickets?", "You can view shows for the next 14 days (2 weeks). However, online reservations must be made at least 2 days before the show date."),
        ("Can I book seats from two different classes in one reservation?", "Yes! You can select seats across Platinum, Gold, and Silver together for the same show and screen."),
        ("How do I receive my tickets?", "You can choose free collection at the cinema box-office counter or courier delivery to your address for an additional ₹50 charge."),
        ("Is my credit card data stored safely?", "Yes. Credit card numbers are encrypted before storage in the database and only the last 4 digits are displayed on receipts."),
    ]
    return render_template("help.html", faqs=faqs)


if __name__ == "__main__":
    init_db()
    app.run(debug=True, port=5000)
