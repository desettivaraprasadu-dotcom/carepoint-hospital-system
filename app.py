import os
from datetime import datetime, date, time, timedelta
from functools import wraps

import click
from flask import Flask, render_template, redirect, url_for, flash, request, abort
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import and_
from dotenv import load_dotenv

load_dotenv()
app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-only-change-this-secret")
app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv("DATABASE_URL", "sqlite:///hospital.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message_category = "info"

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="patient")
    phone = db.Column(db.String(25))
    specialization = db.Column(db.String(100))  # used for doctor accounts
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Availability(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    slot_date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    doctor = db.relationship("User", backref="availability_slots")

class Appointment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    doctor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    availability_id = db.Column(db.Integer, db.ForeignKey("availability.id"), nullable=False)
    reason = db.Column(db.String(500))
    status = db.Column(db.String(20), default="Booked", nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    patient = db.relationship("User", foreign_keys=[patient_id], backref="patient_appointments")
    doctor = db.relationship("User", foreign_keys=[doctor_id], backref="doctor_appointments")
    slot = db.relationship("Availability")

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

def role_required(*roles):
    def decorator(fn):
        @wraps(fn)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return decorator

@app.template_filter("time12")
def time12(value):
    return value.strftime("%I:%M %p") if value else ""

@app.route("/")
def index():
    doctors = User.query.filter_by(role="doctor").order_by(User.name).all()
    return render_template("index.html", doctors=doctors)

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        if not name or not email or len(password) < 8:
            flash("Enter your name and email, and use a password of at least 8 characters.", "error")
        elif User.query.filter_by(email=email).first():
            flash("An account with that email already exists.", "error")
        else:
            user = User(name=name, email=email, phone=phone, role="patient")
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            flash("Registration successful. Please log in.", "success")
            return redirect(url_for("login"))
    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(password):
            login_user(user)
            flash("Welcome back, " + user.name + "!", "success")
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "error")
    return render_template("login.html")

@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))

@app.route("/dashboard")
@login_required
def dashboard():
    if current_user.role == "admin":
        return redirect(url_for("admin_dashboard"))
    if current_user.role == "doctor":
        return redirect(url_for("doctor_dashboard"))
    return redirect(url_for("patient_dashboard"))

@app.route("/patient")
@role_required("patient")
def patient_dashboard():
    upcoming = Appointment.query.join(Availability).filter(
        Appointment.patient_id == current_user.id,
        Appointment.status == "Booked",
        Availability.slot_date >= date.today()
    ).order_by(Availability.slot_date, Availability.start_time).all()
    history = Appointment.query.join(Availability).filter(
        Appointment.patient_id == current_user.id
    ).order_by(Availability.slot_date.desc(), Availability.start_time.desc()).all()
    return render_template("patient_dashboard.html", upcoming=upcoming, history=history)

@app.route("/doctors")
@login_required
def doctors():
    specialization = request.args.get("specialization", "").strip()
    query = User.query.filter_by(role="doctor")
    if specialization:
        query = query.filter(User.specialization.ilike(f"%{specialization}%"))
    return render_template("doctors.html", doctors=query.order_by(User.name).all(), specialization=specialization)

@app.route("/book/<int:doctor_id>", methods=["GET", "POST"])
@role_required("patient")
def book(doctor_id):
    doctor = User.query.filter_by(id=doctor_id, role="doctor").first_or_404()
    if request.method == "POST":
        try:
            slot_id = int(request.form.get("slot_id", "0"))
        except ValueError:
            slot_id = 0
        slot = Availability.query.filter_by(id=slot_id, doctor_id=doctor.id, is_active=True).first()
        if not slot or slot.slot_date < date.today():
            flash("That appointment slot is no longer available.", "error")
        elif Appointment.query.filter_by(availability_id=slot.id, status="Booked").first():
            flash("Sorry, this slot has just been booked. Please choose another.", "error")
        else:
            appointment = Appointment(patient_id=current_user.id, doctor_id=doctor.id,
                                      availability_id=slot.id,
                                      reason=request.form.get("reason", "").strip()[:500])
            db.session.add(appointment)
            db.session.commit()
            flash("Appointment booked successfully.", "success")
            return redirect(url_for("patient_dashboard"))
    slots = Availability.query.filter(
        Availability.doctor_id == doctor.id,
        Availability.is_active.is_(True),
        Availability.slot_date >= date.today()
    ).order_by(Availability.slot_date, Availability.start_time).all()
    booked_ids = {a.availability_id for a in Appointment.query.filter_by(status="Booked").all()}
    slots = [s for s in slots if s.id not in booked_ids]
    return render_template("book.html", doctor=doctor, slots=slots)

@app.route("/cancel/<int:appointment_id>", methods=["POST"])
@role_required("patient")
def cancel_appointment(appointment_id):
    appointment = Appointment.query.filter_by(id=appointment_id, patient_id=current_user.id).first_or_404()
    if appointment.status == "Booked":
        appointment.status = "Cancelled"
        db.session.commit()
        flash("Appointment cancelled.", "success")
    return redirect(url_for("patient_dashboard"))

@app.route("/doctor")
@role_required("doctor")
def doctor_dashboard():
    appointments = Appointment.query.filter_by(doctor_id=current_user.id).join(
        Availability, Appointment.availability_id == Availability.id
    ).order_by(Availability.slot_date, Availability.start_time).all()
    slots = Availability.query.filter_by(doctor_id=current_user.id).order_by(
        Availability.slot_date, Availability.start_time).all()
    return render_template("doctor_dashboard.html", appointments=appointments, slots=slots,
                           min_date=date.today().isoformat())

@app.route("/doctor/availability", methods=["POST"])
@role_required("doctor")
def add_availability():
    try:
        slot_date = date.fromisoformat(request.form.get("slot_date", ""))
        start_time = time.fromisoformat(request.form.get("start_time", ""))
        end_time = time.fromisoformat(request.form.get("end_time", ""))
        if slot_date < date.today() or start_time >= end_time:
            raise ValueError()
        overlap = Availability.query.filter(
            Availability.doctor_id == current_user.id,
            Availability.slot_date == slot_date,
            Availability.is_active.is_(True),
            Availability.start_time < end_time,
            Availability.end_time > start_time
        ).first()
        if overlap:
            flash("This time overlaps another availability slot.", "error")
        else:
            db.session.add(Availability(doctor_id=current_user.id, slot_date=slot_date,
                                        start_time=start_time, end_time=end_time))
            db.session.commit()
            flash("Availability added.", "success")
    except ValueError:
        flash("Please enter a valid future date and a start time before the end time.", "error")
    return redirect(url_for("doctor_dashboard"))

@app.route("/doctor/availability/<int:slot_id>/delete", methods=["POST"])
@role_required("doctor")
def delete_availability(slot_id):
    slot = Availability.query.filter_by(id=slot_id, doctor_id=current_user.id).first_or_404()
    if Appointment.query.filter_by(availability_id=slot.id, status="Booked").first():
        flash("This slot has a booked appointment and cannot be removed.", "error")
    else:
        db.session.delete(slot)
        db.session.commit()
        flash("Availability removed.", "success")
    return redirect(url_for("doctor_dashboard"))

@app.route("/admin")
@role_required("admin")
def admin_dashboard():
    patients = User.query.filter_by(role="patient").order_by(User.created_at.desc()).all()
    doctors = User.query.filter_by(role="doctor").order_by(User.name).all()
    appointments = Appointment.query.order_by(Appointment.created_at.desc()).all()
    return render_template("admin_dashboard.html", patients=patients, doctors=doctors,
                           appointments=appointments)

@app.route("/admin/doctors/add", methods=["POST"])
@role_required("admin")
def admin_add_doctor():
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    specialization = request.form.get("specialization", "").strip()
    password = request.form.get("password", "")
    if not all([name, email, specialization]) or len(password) < 8:
        flash("Complete all doctor fields. Password must be at least 8 characters.", "error")
    elif User.query.filter_by(email=email).first():
        flash("That email is already registered.", "error")
    else:
        doctor = User(name=name, email=email, specialization=specialization, role="doctor")
        doctor.set_password(password)
        db.session.add(doctor)
        db.session.commit()
        flash("Doctor account created.", "success")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/users/<int:user_id>/delete", methods=["POST"])
@role_required("admin")
def admin_delete_user(user_id):
    user = User.query.filter(User.id == user_id, User.role.in_(["doctor", "patient"])).first_or_404()
    if Appointment.query.filter(and_(
        (Appointment.patient_id == user.id) | (Appointment.doctor_id == user.id),
        Appointment.status == "Booked"
    )).first():
        flash("Cannot delete a user with active booked appointments.", "error")
    else:
        if user.role == "doctor":
            Availability.query.filter_by(doctor_id=user.id).delete()
        Appointment.query.filter((Appointment.patient_id == user.id) | (Appointment.doctor_id == user.id)).delete(synchronize_session=False)
        db.session.delete(user)
        db.session.commit()
        flash("User deleted.", "success")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/appointments/<int:appointment_id>/cancel", methods=["POST"])
@role_required("admin")
def admin_cancel_appointment(appointment_id):
    appointment = Appointment.query.get_or_404(appointment_id)
    appointment.status = "Cancelled"
    db.session.commit()
    flash("Appointment status updated.", "success")
    return redirect(url_for("admin_dashboard"))

@app.errorhandler(403)
def forbidden(_):
    return render_template("error.html", code=403, message="You do not have permission to view this page."), 403

@app.errorhandler(404)
def not_found(_):
    return render_template("error.html", code=404, message="The page or record could not be found."), 404

@app.cli.command("init-db")
def init_db():
    """Create database tables."""
    db.create_all()
    click.echo("Database tables created.")

@app.cli.command("create-admin")
@click.option("--name", prompt="Admin name")
@click.option("--email", prompt="Admin email")
@click.password_option()
def create_admin(name, email, password):
    """Create an administrator account."""
    email = email.strip().lower()
    if User.query.filter_by(email=email).first():
        click.echo("An account with that email already exists.")
        return
    admin = User(name=name.strip(), email=email, role="admin")
    admin.set_password(password)
    db.session.add(admin)
    db.session.commit()
    click.echo("Admin account created.")

# Create database tables automatically
with app.app_context():
    db.create_all()

if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "0") == "1")
