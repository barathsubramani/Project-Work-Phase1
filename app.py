import os
import random
import secrets
import uuid
from PIL import Image
from flask import Flask, render_template, redirect, url_for, flash, request, jsonify, Blueprint
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField, FloatField, SelectField, BooleanField, TextAreaField
from wtforms.validators import DataRequired, Email, EqualTo, ValidationError, Length, Optional
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
from flask_wtf.file import FileField, FileAllowed
from functools import wraps

# --- App Configuration ---
app = Flask(__name__)
app.config['SECRET_KEY'] = 'a-very-secret-key-that-no-one-can-guess'
basedir = os.path.abspath(os.path.dirname(__file__))
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(basedir, 'database.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'welcome'
login_manager.login_message = 'Please select a portal and log in to access this page.'
login_manager.login_message_category = 'info'


# --- Database Models ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(128))
    address = db.Column(db.String(200), nullable=True)
    image_file = db.Column(db.String(20), nullable=False, default='default.jpg')
    is_admin = db.Column(db.Boolean, default=False)
    api_key = db.Column(db.String(32), unique=True, nullable=True)
    shipments = db.relationship('Shipment', backref='owner', lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def generate_api_key(self):
        self.api_key = secrets.token_hex(16)


class Shipment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    awb = db.Column(db.String(20), unique=True, nullable=False)
    carrier = db.Column(db.String(50), nullable=False)
    destination = db.Column(db.String(200), nullable=False)
    date = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    status = db.Column(db.String(50), nullable=False, default='Pending Pickup')
    ndr_reason = db.Column(db.String(200), nullable=True)
    cod_amount = db.Column(db.Float, nullable=True)
    cod_status = db.Column(db.String(50), default='Pending')
    last_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# --- Forms ---
class RegistrationForm(FlaskForm):
    company_name = StringField('Company Name', validators=[DataRequired(), Length(min=2, max=100)])
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired(), Length(min=6)])
    confirm_password = PasswordField('Confirm Password', validators=[DataRequired(), EqualTo('password')])
    submit = SubmitField('Create Account')

    def validate_email(self, email):
        user = User.query.filter_by(email=email.data).first()
        if user:
            raise ValidationError('That email is already in use.')


class LoginForm(FlaskForm):
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired()])
    submit = SubmitField('Login')


class AdminLoginForm(FlaskForm):
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired()])
    submit = SubmitField('Login')


class RateForm(FlaskForm):
    package_name = StringField('Package Name', validators=[DataRequired()])
    package_type = SelectField('Package Type', choices=[('document', 'Document'), ('electronics', 'Electronics'),
                                                        ('clothing', 'Clothing'), ('other', 'Other')],
                               validators=[DataRequired()])
    weight = FloatField('Weight (kg)', validators=[DataRequired()])
    cod_amount = FloatField('COD Amount (optional, India only)', validators=[Optional()])
    origin_country = SelectField('Origin Country',
                                 choices=[('India', 'India'), ('USA', 'United States'), ('UK', 'United Kingdom')],
                                 validators=[DataRequired()])
    origin_pincode = StringField('Origin Pincode / Zip', validators=[DataRequired()])
    destination_country = SelectField('Destination Country',
                                      choices=[('India', 'India'), ('USA', 'United States'), ('UK', 'United Kingdom')],
                                      validators=[DataRequired()])
    destination_pincode = StringField('Destination Pincode / Zip', validators=[DataRequired()])
    is_biodegradable = BooleanField('Is Biodegradable?')
    submit = SubmitField('Compare Rates')


class TrackingForm(FlaskForm):
    tracking_id = StringField('Tracking ID (AWB)', validators=[DataRequired()])
    submit = SubmitField('Track')


class UpdateAccountForm(FlaskForm):
    company_name = StringField('Company Name', validators=[DataRequired(), Length(min=2, max=100)])
    email = StringField('Email', validators=[DataRequired(), Email()])
    address = StringField('Address', validators=[Length(max=200)])
    picture = FileField('Update Profile Picture', validators=[FileAllowed(['jpg', 'png', 'jpeg'])])
    submit = SubmitField('Update Profile')

    def validate_email(self, email):
        if email.data != current_user.email:
            user = User.query.filter_by(email=email.data).first()
            if user:
                raise ValidationError('That email is already in use.')


class AdminStatusUpdateForm(FlaskForm):
    status = SelectField('New Status', choices=[
        ('Pending Pickup', 'Pending Pickup'), ('In Transit', 'In Transit'), ('Out for Delivery', 'Out for Delivery'),
        ('Delivered', 'Delivered'), ('NDR - Attempt Failed', 'NDR - Attempt Failed'),
        ('RTO Initiated', 'RTO Initiated'),
        ('RTO Delivered', 'RTO Delivered')
    ], validators=[DataRequired()])
    ndr_reason = TextAreaField('NDR Reason (if applicable)')
    submit = SubmitField('Update')


# --- Helper Functions & Decorators ---
def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash("You must be an admin to access this page.", "danger")
            return redirect(url_for('admin.admin_login'))
        return f(*args, **kwargs)

    return decorated_function


def save_picture(form_picture):
    random_hex = secrets.token_hex(8)
    _, f_ext = os.path.splitext(form_picture.filename)
    picture_fn = random_hex + f_ext
    picture_path = os.path.join(app.root_path, 'static/profile_pics', picture_fn)
    os.makedirs(os.path.dirname(picture_path), exist_ok=True)
    output_size = (150, 150)
    i = Image.open(form_picture)
    i.thumbnail(output_size)
    i.save(picture_path)
    return picture_fn


def calculate_rates(data):
    weight = data.get('weight', 1.0)
    origin_country = data.get('origin_country', 'India')
    dest_country = data.get('destination_country', 'India')

    domestic_carriers = [
        {"name": "Xpressbees Ground", "base": 60, "per_kg": 35, "time": "3-7 Days", "success": "96%"},
        {"name": "Ecom Express", "base": 65, "per_kg": 38, "time": "5-6 Days", "success": "95%"},
        {"name": "DTDC Express", "base": 70, "per_kg": 40, "time": "5-7 Days", "success": "97%"},
        {"name": "Delhivery Air", "base": 80, "per_kg": 45, "time": "2-3 Days", "success": "98%"},
        {"name": "Blue Dart Express", "base": 95, "per_kg": 50, "time": "1-2 Days", "success": "97%"}
    ]
    international_carriers = [
        {"name": "DHL Express", "base": 2000, "per_kg": 800, "time": "4-6 Days", "success": "99%"},
        {"name": "FedEx International", "base": 2200, "per_kg": 850, "time": "3-5 Days", "success": "98%"}
    ]

    results = []
    is_international = origin_country != dest_country
    carriers = international_carriers if is_international else domestic_carriers

    for carrier in carriers:
        rate = carrier['base'] + (carrier['per_kg'] * weight)
        results.append({
            "carrier": carrier['name'],
            "rate": round(rate + random.uniform(0, rate * 0.05), 2),
            "eta": carrier['time'],
            "success_rate": carrier['success']
        })
    return sorted(results, key=lambda x: x['rate'])


# --- Main Routes ---
@app.route('/')
def welcome():
    if current_user.is_authenticated:
        if current_user.is_admin:
            return redirect(url_for('admin.admin_dashboard'))
        return redirect(url_for('home'))
    return render_template('welcome.html', title='Welcome to ShipEasy')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('home'))
    form = LoginForm()
    show_error_modal = False
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data).first()
        if user and user.check_password(form.password.data):
            if user.is_admin:
                flash('Please use the dedicated Admin Portal to log in.', 'warning')
                return redirect(url_for('login'))
            login_user(user, remember=True)
            return redirect(url_for('home'))
        else:
            show_error_modal = True
    return render_template('login.html', title='User Login', form=form, show_error_modal=show_error_modal)


@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('home'))
    form = RegistrationForm()
    if form.validate_on_submit():
        user = User(company_name=form.company_name.data, email=form.email.data)
        user.set_password(form.password.data)
        user.generate_api_key()
        db.session.add(user)
        db.session.commit()
        flash('Your account has been created! You can now log in.', 'success')
        return redirect(url_for('login'))
    return render_template('register.html', title='Register', form=form)


@app.route('/logout')
def logout():
    logout_user()
    return redirect(url_for('welcome'))


@app.route('/home')
@login_required
def home():
    if current_user.is_admin:
        return redirect(url_for('admin.admin_dashboard'))
    return render_template('home.html', title='Dashboard')


@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    form = UpdateAccountForm()
    if form.validate_on_submit():
        if form.picture.data:
            picture_file = save_picture(form.picture.data)
            current_user.image_file = picture_file
        current_user.company_name = form.company_name.data
        current_user.email = form.email.data
        current_user.address = form.address.data
        db.session.commit()
        flash('Your account has been updated!', 'success')
        return redirect(url_for('profile'))
    elif request.method == 'GET':
        form.company_name.data = current_user.company_name
        form.email.data = current_user.email
        form.address.data = current_user.address
    image_file = url_for('static', filename='profile_pics/' + current_user.image_file)
    return render_template('profile.html', title='Profile', image_file=image_file, form=form)


@app.route('/generate_api_key', methods=['POST'])
@login_required
def generate_api_key():
    current_user.generate_api_key()
    db.session.commit()
    flash('A new API key has been generated!', 'success')
    return redirect(url_for('profile'))


@app.route('/get_rates', methods=['GET', 'POST'])
@login_required
def get_rates():
    form = RateForm()
    results = None
    if form.validate_on_submit():
        data = {
            'weight': form.weight.data,
            'origin_country': form.origin_country.data,
            'destination_country': form.destination_country.data
        }
        results = calculate_rates(data)
    return render_template('rates.html', title='Get Rates', form=form, results=results)


@app.route('/book_shipment', methods=['POST'])
@login_required
def book_shipment():
    data = request.get_json()
    if not data or 'carrier' not in data or 'destination' not in data:
        return jsonify({'success': False, 'message': 'Invalid data.'}), 400
    try:
        new_awb = f"AWB{random.randint(100000, 999999)}"
        new_shipment = Shipment(
            awb=new_awb,
            carrier=data['carrier'],
            destination=data['destination'],
            cod_amount=data.get('codAmount'),
            owner=current_user
        )
        db.session.add(new_shipment)
        db.session.commit()
        return jsonify({'success': True, 'awb': new_awb})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': 'Database error.'}), 500


@app.route('/shipments')
@login_required
def shipments():
    user_shipments = Shipment.query.filter_by(user_id=current_user.id).order_by(Shipment.date.desc()).all()
    return render_template('shipments.html', title='Shipments', shipments=user_shipments)


@app.route('/tracking', methods=['GET', 'POST'])
@login_required
def tracking():
    form = TrackingForm()
    shipment = None
    history = None
    if form.validate_on_submit():
        shipment = Shipment.query.filter_by(awb=form.tracking_id.data).first()
        if not shipment or (shipment.user_id != current_user.id and not current_user.is_admin):
            flash('Tracking ID not found for your account.', 'danger')
            shipment = None
        else:
            # Generate mock tracking history
            history = []
            start_date = shipment.date
            # Based on current status, build a plausible history
            if shipment.status == 'Pending Pickup':
                history.append({'status': 'Order Placed', 'time': start_date.strftime('%d %b %Y, %I:%M %p')})
            elif shipment.status == 'In Transit':
                history.append(
                    {'status': 'Shipped', 'time': (start_date + timedelta(hours=4)).strftime('%d %b %Y, %I:%M %p')})
                history.append({'status': 'Order Placed', 'time': start_date.strftime('%d %b %Y, %I:%M %p')})
            elif shipment.status == 'Out for Delivery':
                history.append({'status': 'Out for Delivery',
                                'time': (start_date + timedelta(days=1, hours=2)).strftime('%d %b %Y, %I:%M %p')})
                history.append(
                    {'status': 'Shipped', 'time': (start_date + timedelta(hours=4)).strftime('%d %b %Y, %I:%M %p')})
                history.append({'status': 'Order Placed', 'time': start_date.strftime('%d %b %Y, %I:%M %p')})
            elif shipment.status == 'Delivered':
                history.append(
                    {'status': 'Delivered', 'time': (start_date + timedelta(days=2)).strftime('%d %b %Y, %I:%M %p')})
                history.append({'status': 'Out for Delivery',
                                'time': (start_date + timedelta(days=1, hours=2)).strftime('%d %b %Y, %I:%M %p')})
                history.append(
                    {'status': 'Shipped', 'time': (start_date + timedelta(hours=4)).strftime('%d %b %Y, %I:%M %p')})
                history.append({'status': 'Order Placed', 'time': start_date.strftime('%d %b %Y, %I:%M %p')})
            elif 'NDR' in shipment.status:
                history.append({'status': shipment.status,
                                'time': (start_date + timedelta(days=1, hours=6)).strftime('%d %b %Y, %I:%M %p')})
                history.append({'status': 'Out for Delivery',
                                'time': (start_date + timedelta(days=1, hours=2)).strftime('%d %b %Y, %I:%M %p')})
                history.append(
                    {'status': 'Shipped', 'time': (start_date + timedelta(hours=4)).strftime('%d %b %Y, %I:%M %p')})
                history.append({'status': 'Order Placed', 'time': start_date.strftime('%d %b %Y, %I:%M %p')})

    return render_template('tracking.html', title='Track Shipment', form=form, shipment=shipment, history=history)


@app.route('/reconciliation')
@login_required
def reconciliation():
    cod_shipments = Shipment.query.filter(
        Shipment.user_id == current_user.id,
        Shipment.cod_amount.isnot(None)
    ).order_by(Shipment.date.desc()).all()
    return render_template('reconciliation.html', title='COD Reconciliation', cod_shipments=cod_shipments)


@app.route('/ndr')
@login_required
def ndr_management():
    ndr_shipments = Shipment.query.filter(
        Shipment.user_id == current_user.id,
        Shipment.status.in_(['NDR - Attempt Failed', 'RTO Initiated'])
    ).order_by(Shipment.date.desc()).all()
    return render_template('ndr.html', title='NDR Management', ndr_shipments=ndr_shipments)


@app.route('/reattempt_delivery/<int:shipment_id>', methods=['POST'])
@login_required
def reattempt_delivery(shipment_id):
    shipment = Shipment.query.get_or_404(shipment_id)
    if shipment.owner != current_user:
        return redirect(url_for('ndr_management'))

    shipment.status = 'Out for Delivery'  # Reset status for re-attempt
    shipment.ndr_reason = None
    db.session.commit()
    flash(f'Re-attempt for shipment {shipment.awb} has been scheduled.', 'success')
    return redirect(url_for('ndr_management'))


@app.route('/return_to_origin/<int:shipment_id>', methods=['POST'])
@login_required
def return_to_origin(shipment_id):
    shipment = Shipment.query.get_or_404(shipment_id)
    if shipment.owner != current_user:
        return redirect(url_for('ndr_management'))

    shipment.status = 'RTO Initiated'
    shipment.ndr_reason = 'User requested return to origin.'
    db.session.commit()
    flash(f'Return to Origin has been initiated for shipment {shipment.awb}.', 'info')
    return redirect(url_for('ndr_management'))


# --- Admin Blueprint ---
admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


@admin_bp.route('/login', methods=['GET', 'POST'])
def admin_login():
    if current_user.is_authenticated and current_user.is_admin:
        return redirect(url_for('admin.admin_dashboard'))
    form = AdminLoginForm()
    show_error_modal = False
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data).first()
        if user and user.check_password(form.password.data) and user.is_admin:
            login_user(user, remember=True)
            return redirect(url_for('admin.admin_dashboard'))
        else:
            show_error_modal = True
    return render_template('admin/login.html', title='Admin Login', form=form, show_error_modal=show_error_modal)


@admin_bp.route('/dashboard', methods=['GET', 'POST'])
@login_required
@admin_required
def admin_dashboard():
    form = AdminStatusUpdateForm()
    all_shipments = Shipment.query.order_by(Shipment.date.desc()).all()
    return render_template('admin/dashboard.html', title='Admin Dashboard', shipments=all_shipments, form=form)


@admin_bp.route('/update_status/<int:shipment_id>', methods=['POST'])
@login_required
@admin_required
def admin_update_status(shipment_id):
    shipment = Shipment.query.get_or_404(shipment_id)
    shipment.status = request.form.get('status')
    if shipment.status == 'NDR - Attempt Failed':
        shipment.ndr_reason = request.form.get('ndr_reason') or 'Delivery attempt failed.'
    else:
        shipment.ndr_reason = None
    db.session.commit()
    flash(f'Shipment {shipment.awb} status has been updated.', 'success')
    return redirect(url_for('admin.admin_dashboard'))


@admin_bp.route('/cod')
@login_required
@admin_required
def admin_cod():
    cod_shipments = Shipment.query.filter(Shipment.cod_amount.isnot(None)).order_by(Shipment.date.desc()).all()
    return render_template('admin/cod.html', title='Admin COD Management', cod_shipments=cod_shipments)


@admin_bp.route('/update_cod_status/<int:shipment_id>', methods=['POST'])
@login_required
@admin_required
def admin_update_cod_status(shipment_id):
    shipment = Shipment.query.get_or_404(shipment_id)
    new_status = request.form.get('cod_status')
    if new_status in ['Pending', 'Collected', 'Remitted']:
        shipment.cod_status = new_status
        db.session.commit()
        flash(f'COD status for {shipment.awb} updated to {new_status}.', 'success')
    else:
        flash('Invalid COD status.', 'danger')
    return redirect(url_for('admin.admin_cod'))


app.register_blueprint(admin_bp)


# --- API Route ---
@app.route('/api/v1/get_rates', methods=['POST'])
def api_get_rates():
    auth_header = request.headers.get('Authorization')
    if not auth_header or not auth_header.startswith('Bearer '):
        return jsonify({"error": "Authorization header missing or invalid"}), 401
    api_key = auth_header.split(' ')[1]
    user = User.query.filter_by(api_key=api_key).first()
    if not user:
        return jsonify({"error": "Invalid API Key"}), 403
    data = request.get_json()
    required_fields = ['weight', 'origin_country', 'origin_pincode', 'destination_country', 'destination_pincode']
    if not data or not all(field in data for field in required_fields):
        return jsonify({"error": "Missing required fields"}), 400
    results = calculate_rates(data)
    return jsonify(results), 200


# --- Init Function ---
def create_admin():
    with app.app_context():
        db.create_all()
        admin_email = 'admin@shipeasy.com'
        if not User.query.filter_by(email=admin_email).first():
            admin_pass = 'adminpassword'
            admin = User(company_name='ShipEasy Admin', email=admin_email, is_admin=True)
            admin.set_password(admin_pass)
            admin.generate_api_key()
            db.session.add(admin)
            db.session.commit()
            print("--- Admin User Created ---")
            print(f"Email: {admin_email}")
            print(f"Password: {admin_pass}")
            print("--------------------------")


if __name__ == '__main__':
    create_admin()
    app.run(debug=True)

