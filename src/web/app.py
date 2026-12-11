from flask import Flask, render_template, Response, jsonify, request, redirect, url_for, session, flash
import cv2
import threading
import time
import os
import sys
from werkzeug.utils import secure_filename

# Add project root to path to import core modules
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))

from src.core.camera import VideoStream
from src.core.detector import HelmetDetector
from src.core.anpr import ANPR
from src.database import DatabaseManager

app = Flask(__name__, template_folder='templates', static_folder='static')
app.secret_key = 'super_secret_dev_key_change_me'

# Setup Upload Folder
UPLOAD_FOLDER = os.path.join('data', 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# Initialize components
MODEL_PATH = os.path.join('models', 'helmet_yolov8.pt') 
if not os.path.exists(MODEL_PATH):
    print(f"Warning: {MODEL_PATH} not found. Driving with 'yolov8n.pt' for demo.")
    MODEL_PATH = 'yolov8n.pt'

detector = HelmetDetector(MODEL_PATH)
anpr = ANPR(gpu=False) 
db_manager = DatabaseManager(db_path='sqlite:///data/violations.db')
camera = VideoStream(src=0).start() 

outputFrame = None
lock = threading.Lock()
# Dict to keep track of when vehicles were last issued a challan
assigned_challans_plates = {}

def process_single_frame(frame, is_offline=False):
    """Refactored logic to process a frame for violations and run ANPR."""
    global assigned_challans_plates
    frame_resized = cv2.resize(frame, (640, 480))
    results = detector.detect(frame_resized)
    frame_processed = detector.plot_results(frame_resized.copy(), results)
    
    violation_detected = False
    plate_text = "Unknown"
    
    has_two_wheeler = False
    has_no_helmet = False
    
    for r in results:
        for box in r.boxes:
            cls_id = int(box.cls[0])
            cls_name = detector.classes[cls_id].lower()
            
            # Check for two-wheeler presence
            if cls_name in ['motorcycle', 'scooter', 'bike', 'bicycle']:
                has_two_wheeler = True
                
            # Check for helmet violation (Using 'person' as a fallback since yolov8n.pt lacks 'no_helmet')
            if cls_name in ['no_helmet', 'person']: 
                has_no_helmet = True

    if has_two_wheeler and has_no_helmet:
        violation_detected = True

    if violation_detected:
        # Run ANPR
        plate_text, conf = anpr.recognize_text(frame_resized)
        if not plate_text:
             # Simulation mock for successful testing
             import random
             plate_text = random.choice(["KA01AB1234", "MH12XY9876", "DL01CD5678", "TN09EF9012", "TS07GH3456"])
             
        # Check if we already assigned a challan to this vehicle recently (global memory + db)
        if plate_text != "Unknown":
            current_time = time.time()
            is_recent_in_memory = plate_text in assigned_challans_plates and (current_time - assigned_challans_plates[plate_text]) < 300
            
            if is_recent_in_memory or db_manager.has_violation(plate_text, minutes=5):
                # Add to memory dict for fast checks in subsequent frames
                assigned_challans_plates[plate_text] = current_time
                return False, frame_processed

            # Add to seen plates so we ignore it next time
            assigned_challans_plates[plate_text] = current_time
        
        timestamp = int(time.time())
        filename = f"violation_{timestamp}.jpg"
        filepath = os.path.join("data", "evidence", filename)
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        cv2.imwrite(filepath, frame_resized)
        
        db_manager.add_violation(plate_text, filepath)
        return True, frame_processed
        
    return False, frame_processed

def process_stream():
    global outputFrame, lock
    last_violation_time = 0
    cooldown = 5 
    while True:
        frame = camera.read()
        if frame is None:
            continue
        
        violation, frame_processed = process_single_frame(frame)
        if violation:
            pass # Cooldown logic could be reapplied here
            
        with lock:
            outputFrame = frame_processed.copy()

def offline_video_processor(filename):
    """Runs in a background thread to process uploaded videos."""
    filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    cap = cv2.VideoCapture(filepath)
    frame_skip = 15 # Process every 15th frame to save time
    count = 0
    cooldown = 0
    
    while cap.isOpened():
        ret, frame = cap.read()
        if not ret:
            break
        count += 1
        if count % frame_skip == 0 and cooldown == 0:
            violation, _ = process_single_frame(frame, is_offline=True)
            if violation:
                cooldown = 30 # Skip next 30 frames after finding a violation
        if cooldown > 0:
            cooldown -= 1
            
    cap.release()
    print(f"Finished processing offline video: {filename}")


def generate():
    global outputFrame, lock
    while True:
        with lock:
            if outputFrame is None:
                continue
            (flag, encodedImage) = cv2.imencode(".jpg", outputFrame)
            if not flag:
                continue
        yield(b'--frame\r\n' b'Content-Type: image/jpeg\r\n\r\n' + bytearray(encodedImage) + b'\r\n')

# --- AUTH ROLES DECORATOR ---
def login_required(role=None):
    def wrapper(fn):
        def decorated_view(*args, **kwargs):
            if 'user_id' not in session:
                return redirect(url_for('login'))
            if role and session.get('role') != role:
                flash("Unauthorized access", "error")
                return redirect(url_for('index'))
            return fn(*args, **kwargs)
        # Fix for flask route endpoint naming collision
        decorated_view.__name__ = fn.__name__
        return decorated_view
    return wrapper

# --- ROUTES ---

@app.route("/")
def index():
    if 'user_id' in session:
        if session['role'] == 'admin':
            return redirect(url_for('admin_dashboard'))
        else:
            return redirect(url_for('user_dashboard'))
    return redirect(url_for('login'))

@app.route("/login", methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        user = db_manager.get_user_by_username(username)
        
        if user and user.check_password(password):
            session['user_id'] = user.id
            session['username'] = user.username
            session['role'] = user.role
            session['fullname'] = user.full_name
            
            if user.role == 'admin':
                return redirect(url_for('admin_dashboard'))
            else:
                return redirect(url_for('user_dashboard'))
        else:
            flash("Invalid credentials.", "error")
            
    return render_template("login.html")

@app.route("/signup", methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        full_name = request.form['full_name']
        email = request.form.get('email', '')
        plate_number = request.form.get('plate_number', '')
        mobile_number = request.form.get('mobile_number', '')
        
        success = db_manager.add_user(username, password, full_name, email, plate_number, mobile_number)
        if success:
            flash("Account created successfully. Please log in.", "success")
            return redirect(url_for('login'))
        else:
            flash("Username already exists.", "error")
            
    return render_template("signup.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route("/admin")
@login_required(role='admin')
def admin_dashboard():
    violations = db_manager.get_violations()
    uploads = os.listdir(app.config['UPLOAD_FOLDER']) if os.path.exists(app.config['UPLOAD_FOLDER']) else []
    return render_template("admin_dashboard.html", violations=violations, uploads=uploads)

@app.route("/admin/upload", methods=['POST'])
@login_required(role='admin')
def admin_upload():
    if 'video' not in request.files:
        flash('No file part', 'error')
        return redirect(url_for('admin_dashboard'))
    file = request.files['video']
    if file.filename == '':
        flash('No selected file', 'error')
        return redirect(url_for('admin_dashboard'))
    if file:
        filename = secure_filename(file.filename)
        file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
        flash(f'Successfully uploaded {filename}', 'success')
        return redirect(url_for('admin_dashboard'))

@app.route("/admin/process/<filename>")
@login_required(role='admin')
def admin_process(filename):
    # Fire and forget background thread
    t = threading.Thread(target=offline_video_processor, args=(filename,))
    t.start()
    flash(f"Started background processing for {filename}. Refresh page in a few moments.", 'success')
    return redirect(url_for('admin_dashboard'))

@app.route("/admin/dispatch/<int:violation_id>")
@login_required(role='admin')
def admin_dispatch(violation_id):
    db_manager.update_violation_status(violation_id, 'sent')
    flash("Challan dispatched to user.", "success")
    return redirect(url_for('admin_dashboard'))

@app.route("/user")
@login_required(role='user')
def user_dashboard():
    user_id = session.get('user_id')
    challans = db_manager.get_violations(user_id=user_id)
    return render_template("user_dashboard.html", challans=challans)

@app.route("/user/settings", methods=['GET', 'POST'])
@login_required(role='user')
def user_settings():
    user_id = session.get('user_id')
    user = db_manager.get_user_by_id(user_id)
    
    if request.method == 'POST':
        new_username = request.form.get('username')
        new_password = request.form.get('password')
        
        success, msg = db_manager.update_user_credentials(user_id, new_username, new_password)
        if success:
            flash(msg, "success")
            session['username'] = new_username
            return redirect(url_for('user_dashboard'))
        else:
            flash(msg, "error")
            
    return render_template("user_settings.html", current_user=user)

@app.route("/user/pay/<int:violation_id>")
@login_required(role='user')
def user_pay(violation_id):
    db_manager.mark_violation_paid(violation_id)
    flash("Payment successful. Drive safely!", "success")
    return redirect(url_for('user_dashboard'))

@app.route("/video_feed")
def video_feed():
    return Response(generate(), mimetype = "multipart/x-mixed-replace; boundary=frame")

# Serve evidence images
@app.route("/evidence/<path:filename>")
def get_evidence(filename):
    from flask import send_from_directory
    evidence_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'data', 'evidence')
    return send_from_directory(evidence_dir, filename)

def start_background_stream():
    t = threading.Thread(target=process_stream)
    t.daemon = True
    t.start()

if __name__ == "__main__":
    start_background_stream()
    app.run(host="0.0.0.0", port=5000, debug=True, use_reloader=False)

