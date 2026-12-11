from sqlalchemy import create_engine, Column, Integer, String, DateTime, Boolean, ForeignKey
from sqlalchemy.orm import sessionmaker, declarative_base, relationship
from werkzeug.security import generate_password_hash, check_password_hash
import datetime
import os

Base = declarative_base()

class User(Base):
    __tablename__ = 'users'

    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    password_hash = Column(String, nullable=False)
    full_name = Column(String, nullable=False)
    email = Column(String)
    plate_number = Column(String)
    mobile_number = Column(String)
    role = Column(String, default='user') # 'admin' or 'user'
    
    violations = relationship('Violation', back_populates='user')

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Violation(Base):
    __tablename__ = 'violations'

    id = Column(Integer, primary_key=True)
    timestamp = Column(DateTime, default=datetime.datetime.now)
    plate_number = Column(String)
    image_path = Column(String) # Path to the evidence image
    video_path = Column(String, nullable=True) # Optional path to video clip
    status = Column(String, default='pending') # pending, sent
    fine_amount = Column(Integer, default=500)
    is_paid = Column(Boolean, default=False)
    
    # Optional foreign key to match a user if ANPR map is successful
    user_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    user = relationship('User', back_populates='violations')

    def to_dict(self):
        return {
            'id': self.id,
            'timestamp': self.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
            'plate_number': self.plate_number,
            'image_path': self.image_path,
            'status': self.status,
            'fine_amount': self.fine_amount,
            'is_paid': self.is_paid,
            'user_id': self.user_id,
            'user_name': self.user.full_name if self.user else "Unknown"
        }

class DatabaseManager:
    def __init__(self, db_path='sqlite:///data/violations.db'):
        # Ensure data directory exists
        if db_path.startswith('sqlite:///'):
            path = db_path.replace('sqlite:///', '')
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            
        self.engine = create_engine(db_path)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self._seed_data()

    def _seed_data(self):
        """Seeds the database with an admin and some dummy users with number plates."""
        session = self.Session()
        # Seed Admin
        if not session.query(User).filter_by(username='admin').first():
            admin = User(username='admin', full_name='System Administrator', role='admin')
            admin.set_password('admin123')
            session.add(admin)
        
        # Seed test user (Useful for fallback ANPR matches)
        if not session.query(User).filter_by(username='john').first():
            john = User(username='john', full_name='John Doe', role='user', plate_number='KA01AB1234')
            john.set_password('john123')
            session.add(john)
            
        if not session.query(User).filter_by(username='jane').first():
            jane = User(username='jane', full_name='Jane Smith', role='user', plate_number='MH12XY9876')
            jane.set_password('jane123')
            session.add(jane)

        session.commit()
        session.close()

    def add_violation(self, plate_number, image_path):
        session = self.Session()
        
        # Make a simplistic effort to find User by plate_number (ignoring case/whitespace differences ideally)
        matched_user = None
        if plate_number and plate_number != "Unknown":
            # Very basic string match, in real app needs fuzzing
            safe_plate = "".join(e for e in plate_number if e.isalnum()).upper()
            all_users = session.query(User).all()
            for u in all_users:
                if u.plate_number and u.plate_number.upper() in safe_plate:
                    matched_user = u
                    break
        
        # Auto-create user with plate_number as username/password if not found
        if not matched_user and plate_number and plate_number != "Unknown":
            safe_plate = "".join(e for e in plate_number if e.isalnum()).upper()
            username = safe_plate
            new_user = User(
                username=username,
                full_name=f"Owner of {safe_plate}",
                plate_number=plate_number,
                role='user'
            )
            new_user.set_password(username)
            session.add(new_user)
            session.commit()
            matched_user = new_user

        user_id = matched_user.id if matched_user else None
        
        new_violation = Violation(plate_number=plate_number, image_path=image_path, user_id=user_id)
        session.add(new_violation)
        session.commit()
        v_id = new_violation.id
        session.close()
        return v_id

    def get_violations(self, user_id=None):
        session = self.Session()
        query = session.query(Violation)
        if user_id:
            query = query.filter(Violation.user_id == user_id)
        violations = query.order_by(Violation.timestamp.desc()).all()
        results = [v.to_dict() for v in violations]
        session.close()
        return results

    def has_violation(self, plate_number, minutes=5):
        session = self.Session()
        time_threshold = datetime.datetime.now() - datetime.timedelta(minutes=minutes)
        v = session.query(Violation).filter(
            Violation.plate_number == plate_number,
            Violation.timestamp >= time_threshold
        ).first()
        session.close()
        return v is not None
    
    def add_user(self, username, password, full_name, email, plate_number, mobile_number=None):
        session = self.Session()
        # Check if username already exists
        if session.query(User).filter_by(username=username).first():
            session.close()
            return False

        new_user = User(
            username=username, 
            full_name=full_name, 
            email=email, 
            plate_number=plate_number, 
            mobile_number=mobile_number,
            role='user'
        )
        new_user.set_password(password)
        session.add(new_user)
        session.commit()
        session.close()
        return True

    def get_user_by_username(self, username):
        session = self.Session()
        user = session.query(User).filter_by(username=username).first()
        session.close()
        return user
        
    def get_user_by_id(self, user_id):
        session = self.Session()
        user = session.query(User).filter_by(id=user_id).first()
        session.close()
        return user

    def update_violation_status(self, violation_id, new_status):
        session = self.Session()
        v = session.query(Violation).filter_by(id=violation_id).first()
        if v:
            v.status = new_status
            session.commit()
        session.close()

    def mark_violation_paid(self, violation_id):
        session = self.Session()
        v = session.query(Violation).filter_by(id=violation_id).first()
        if v:
            v.is_paid = True
            v.status = 'paid'
            session.commit()
        session.close()

    def update_user_credentials(self, user_id, new_username, new_password):
        session = self.Session()
        # Check if new username exists for a different user
        existing_user = session.query(User).filter(User.username == new_username, User.id != user_id).first()
        if existing_user:
            session.close()
            return False, "Username is already taken."
        
        user = session.query(User).filter_by(id=user_id).first()
        if user:
            user.username = new_username
            if new_password:
                user.set_password(new_password)
            session.commit()
            session.close()
            return True, "Credentials updated successfully."
        session.close()
        return False, "User not found."
