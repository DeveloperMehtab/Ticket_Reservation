# Online Cinema Ticket Reservation System

A simple, beginner-friendly Python + Flask + SQLite web application built for the B.Tech Final Year Project (GNIT / MAKAUT CSE Batch 2023–2027), implementing all requirements from the specification (`STU021_PK.DOC`).

## Features Included
- **User Registration & Login**: Create an account (with simulated email confirmation showing login ID & password), log in from the front page, and change password after login.
- **5 Screens & 3 Seat Classes**: 5 multiplex screens (`Screen 1` to `Screen 5`), each with `Platinum` (₹400), `Gold` (₹250), and `Silver` (₹150) classes.
- **50% Online Quota**: Exactly 50% of the seats in every screen and class are allocated for online booking.
- **2-to-14 Day Booking Window & Holiday Calendar**: Shows are listed for the next 14 days; booking is blocked if the show is within 2 days (`< 2 days` notice), with a visual holiday calendar highlighting public/national holidays.
- **Multi-Class Seat Selection**: Select available seats from one or multiple classes for the same show and screen.
- **Fare Calculation, Encryption & Delivery Mode**: Automatic fare calculation, XOR/Base64 demonstration encryption of credit card numbers in storage, and choice between **Box-Office Counter Pickup (Free)** or **Courier Delivery (+₹50)**.
- **Email Notification Log & Q&A Help Page**: Displays simulated confirmation emails (registration & booking confirmation) right inside the app so you can demonstrate email triggers offline without SMTP setup, plus a Q&A Help page.

## How to Run Locally
1. Make sure Python 3.9+ is installed.
2. Open a terminal in the `cinema_ticket_reservation` folder and install Flask:
   ```bash
   pip install -r requirements.txt
   ```
3. Run the application:
   ```bash
   python app.py
   ```
4. Open your browser and go to:
   `http://127.0.0.1:5000`

> **Tip for Demo / Viva:** On the first run, the app automatically creates `cinema.db` and populates 5 screens, 3 seat classes per screen, holidays, and movie shows across days 1 to 14 (so you can demonstrate both blocked shows within 2 days and bookable shows between days 2 and 14).
