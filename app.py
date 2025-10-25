from flask import Flask, render_template, request, jsonify, redirect, url_for, session, g, flash
import sqlite3
import os
import re
from datetime import datetime
from flask_bcrypt import Bcrypt
from dotenv import load_dotenv
import csv
from io import StringIO

# Load environment variables from .env file
load_dotenv()

# --- NLTK Imports and Initialization ---
try:
    from nltk.stem import WordNetLemmatizer
    try:
        import nltk
        nltk.data.find('corpora/wordnet')
        nltk.data.find('tokenizers/punkt')
        lemmatizer = WordNetLemmatizer()
    except LookupError:
        print("WARNING: NLTK data missing. Chatbot will use basic matching.")
        lemmatizer = None
except ImportError:
    print("WARNING: NLTK not found. Chatbot will use basic matching.")
    lemmatizer = None

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'fallback_key_development_only')
bcrypt = Bcrypt(app)

# --- Database Configuration ---
DB_NAME = 'legalmate.db'
def get_db():
    """Get database connection with proper error handling"""
    if 'db' not in g:
        try:
            g.db = sqlite3.connect(DB_NAME)
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
        except sqlite3.Error as e:
            print(f"Database connection error: {e}")
            return None
    return g.db

@app.teardown_appcontext
def close_db(error):
    """Close database connection at the end of request"""
    db = g.pop('db', None)
    if db is not None:
        db.close()

def init_db():
    """Initialize database with proper schema"""
    try:
        db = get_db()
        if db is None:
            return False
            
        cursor = db.cursor()

        # Create tables with improved schema
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                phone TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS advocates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                specialization TEXT NOT NULL,
                location TEXT NOT NULL,
                experience_years INTEGER DEFAULT 0,
                consultation_fee DECIMAL(10,2) DEFAULT 500.00,
                is_available BOOLEAN DEFAULT 1,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS admin (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS faq (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT UNIQUE NOT NULL,
                answer TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                advocate_id INTEGER NOT NULL,
                date TEXT NOT NULL,
                time TEXT NOT NULL,
                case_details TEXT,
                status TEXT DEFAULT 'pending',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (advocate_id) REFERENCES advocates (id)
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                message TEXT NOT NULL,
                response TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_id INTEGER UNIQUE NOT NULL,
                amount DECIMAL(10,2) NOT NULL,
                status TEXT DEFAULT 'pending',
                transaction_id TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (booking_id) REFERENCES bookings (id)
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS ratings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_id INTEGER UNIQUE NOT NULL,
                advocate_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                rating INTEGER CHECK (rating >= 1 AND rating <= 5),
                review TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (booking_id) REFERENCES bookings (id),
                FOREIGN KEY (advocate_id) REFERENCES advocates (id),
                FOREIGN KEY (user_id) REFERENCES users (id)
            )
        ''')

        # --- PROFESSIONAL CHATBOT TABLES ---
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS chat_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                is_favorite BOOLEAN DEFAULT 0,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (session_id) REFERENCES chat_sessions (id) ON DELETE CASCADE
            )
        ''')

        # Add indexes for better performance
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_chat_sessions_user_id ON chat_sessions(user_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_chat_messages_session_id ON chat_messages(session_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated ON chat_sessions(updated_at DESC)')

        # Create initial admin user
        cursor.execute("SELECT COUNT(*) FROM admin")
        if cursor.fetchone()[0] == 0:
            admin_password = bcrypt.generate_password_hash('admin123').decode('utf-8')
            cursor.execute("INSERT INTO admin (username, password) VALUES (?, ?)", 
                          ('admin@legalmate.com', admin_password))
            print("Admin user created: admin@legalmate.com / admin123")

        # Add sample FAQs
        cursor.execute("SELECT COUNT(*) FROM faq")
        if cursor.fetchone()[0] == 0:
            sample_faqs = [
                ("what is a contract", "A contract is a legally binding agreement between two or more parties that creates obligations enforceable by law."),
                ("how to file a lawsuit", "To file a lawsuit, you need to draft a complaint outlining your claims, file it with the appropriate court, and serve the defendant with the legal documents."),
                ("what is intellectual property", "Intellectual property refers to creations of the mind like inventions, literary works, designs, symbols, names, and images used in commerce."),
                ("what are my rights as a tenant", "Tenant rights typically include the right to habitable housing, privacy, protection against unfair eviction, and the right to have repairs made in a timely manner."),
                ("how does divorce process work", "The divorce process involves filing a petition, division of marital assets, child custody arrangements, spousal support decisions, and obtaining a final decree from the court."),
                ("what is power of attorney", "A power of attorney is a legal document that allows someone to make decisions on your behalf regarding finances, healthcare, or other matters if you become unable to do so."),
                ("how to write a will", "To write a will, you should list your assets, choose beneficiaries, appoint an executor, sign the document in the presence of witnesses, and consider legal advice for complex estates."),
                ("what is consumer protection law", "Consumer protection laws are designed to ensure fair competition and protect consumers from unfair business practices, fraud, and dangerous products."),
                ("what are employment rights", "Employment rights include fair wages, safe working conditions, protection from discrimination, and the right to organize and bargain collectively."),
                ("how does child custody work", "Child custody decisions are based on the best interests of the child, considering factors like parental capability, child's preferences, and stability of home environment.")
            ]
            cursor.executemany("INSERT INTO faq (question, answer) VALUES (?, ?)", sample_faqs)
            print("Sample FAQs added to database")

        db.commit()
        print("Database initialized successfully with professional chatbot tables!")
        return True
        
    except sqlite3.Error as e:
        print(f"Database initialization error: {e}")
        return False

# --- Chatbot Logic ---
def generate_chat_title(user_query):
    """Generate a meaningful title for the chat session"""
    words = user_query.lower().split()[:5]  # Take first 5 words
    meaningful_words = [word for word in words if len(word) > 3][:3]  # Take meaningful words
    title = ' '.join(meaningful_words).title() if meaningful_words else 'Legal Consultation'
    return f"{title}..." if len(title) > 20 else title

def advanced_semantic_match(user_query, faqs):
    """Advanced semantic matching with context understanding"""
    user_lower = user_query.lower()
    
    # Legal context patterns
    legal_contexts = {
        'contract': ['agreement', 'sign', 'terms', 'obligation', 'breach', 'enforce'],
        'lawsuit': ['sue', 'court', 'file', 'complaint', 'litigation', 'case'],
        'divorce': ['marriage', 'spouse', 'separation', 'alimony', 'custody', 'marital'],
        'property': ['house', 'land', 'real estate', 'ownership', 'deed', 'mortgage'],
        'tenant': ['rent', 'lease', 'landlord', 'eviction', 'deposit', 'rental'],
        'employment': ['job', 'work', 'employer', 'salary', 'termination', 'discrimination'],
        'criminal': ['arrest', 'crime', 'police', 'charge', 'defense', 'trial'],
        'family': ['child', 'parent', 'marriage', 'adoption', 'support', 'guardianship'],
        'business': ['company', 'partnership', 'incorporation', 'contract', 'liability'],
        'intellectual': ['patent', 'trademark', 'copyright', 'invention', 'creative']
    }
    
    best_match_score = 0
    best_answer = None
    
    for question, answer in faqs:
        score = 0
        
        # Direct word matches
        user_words = set(user_lower.split())
        question_words = set(question.lower().split())
        common_words = user_words.intersection(question_words)
        score += len(common_words) * 2
        
        # Context-based scoring
        for context, keywords in legal_contexts.items():
            context_in_query = any(keyword in user_lower for keyword in keywords)
            context_in_question = any(keyword in question.lower() for keyword in keywords)
            
            if context_in_query and context_in_question:
                score += 5
                break
        
        # Phrase matching
        if any(phrase in user_lower for phrase in question.lower().split()[:3]):
            score += 3
        
        # Length bonus for substantial queries
        if len(user_words) >= 4 and score > 0:
            score += 2
        
        if score > best_match_score:
            best_match_score = score
            best_answer = answer
    
    return best_match_score, best_answer

def get_enhanced_chatbot_response(user_query, session_id=None):
    """Professional chatbot response with context awareness"""
    try:
        db = get_db()
        if db is None:
            return "I'm experiencing technical difficulties. Please try again shortly."

        cursor = db.cursor()
        cursor.execute("SELECT question, answer FROM faq")
        faqs = cursor.fetchall()

        if not faqs:
            return "I'm still building my legal knowledge base. Please consult with a legal professional for specific advice."

        # Get chat history for context if session exists
        context_messages = []
        if session_id:
            cursor.execute("""
                SELECT role, content FROM chat_messages 
                WHERE session_id = ? 
                ORDER BY timestamp DESC 
                LIMIT 6
            """, (session_id,))
            context_messages = cursor.fetchall()

        # Enhanced semantic matching
        score, best_answer = advanced_semantic_match(user_query, faqs)

        if score >= 3 and best_answer:
            return best_answer
        
        # Context-aware fallback responses
        if context_messages:
            # Analyze conversation context
            recent_user_messages = [msg[1] for msg in context_messages if msg[0] == 'user'][:2]
            if recent_user_messages:
                return f"""Based on our conversation about '{recent_user_messages[0]}', I understand you're seeking legal information about '{user_query}'.

While I don't have specific precedents for this exact situation, here's my general guidance:

📋 **Recommended Steps:**
1. Document all relevant details and timelines
2. Gather any contracts, communications, or evidence
3. Consult with a specialized legal professional
4. Understand your specific rights and obligations

🔍 **For more precise assistance:**
• Use our advocate directory to find experts in this area
• Check local legal aid resources
• Review relevant legal self-help guides

Would you like me to help you find advocates specializing in this matter?"""

        # General fallback for new conversations
        return f"""I understand you're asking about **{user_query}**. 

As a legal information assistant, I can help you understand:

⚖️ **Legal Concepts & Definitions**
📋 **General Legal Processes**  
🛡️ **Rights & Responsibilities Overview**
🔗 **Connections to Legal Professionals**

**For this specific query, I recommend:**
1. Consulting with a qualified legal professional
2. Reviewing our FAQ section for related topics
3. Exploring our advocate directory for specialists

💡 **Tip:** The more specific your question, the better I can assist you. For example:
• "What are the requirements for a valid contract?"
• "How does child custody determination work?"
• "What are tenant rights regarding security deposits?"

How else can I help you today?"""

    except Exception as e:
        print(f"Enhanced chatbot error: {e}")
        return "I apologize, but I'm having difficulty processing your request. Please try rephrasing your question or try again later."

# --- Main Routes ---
@app.route('/')
def home():
    """Home page - redirects to appropriate dashboard if logged in"""
    if 'user_id' in session:
        return redirect(url_for('user_dashboard'))
    if 'advocate_id' in session:
        return redirect(url_for('advocate_dashboard'))
    if 'admin_id' in session:
        return redirect(url_for('admin_dashboard'))
    return render_template('home.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    """User registration"""
    if request.method == 'POST':
        try:
            name = request.form.get('name', '').strip()
            email = request.form.get('email', '').strip().lower()
            password = request.form.get('password', '')
            phone = request.form.get('phone', '').strip()

            # --- Basic validation ---
            if not name or not email or not password or not phone:
                flash("All fields are required.", 'error')
                return render_template('register.html')

            if len(password) < 6:
                flash("Password must be at least 6 characters long.", 'error')
                return render_template('register.html')

            # --- Phone number validation ---
            if not re.match(r'^\d{10}$', phone):
                flash("Please enter a valid 10-digit mobile number.", 'error')
                return render_template('register.html')

            db = get_db()
            if db is None:
                flash("Database error. Please try again.", 'error')
                return render_template('register.html')

            cursor = db.cursor()

            # --- Check if email already exists ---
            cursor.execute("SELECT id FROM users WHERE email = ?", (email,))
            if cursor.fetchone():
                flash("Email address already registered. Please login.", 'error')
                return render_template('register.html')

            # --- Save user ---
            hashed_password = bcrypt.generate_password_hash(password).decode('utf-8')
            cursor.execute("INSERT INTO users (name, email, password, phone) VALUES (?, ?, ?, ?)",
                           (name, email, hashed_password, phone))
            db.commit()

            flash("Registration successful! Please login.", 'success')
            return redirect(url_for('login'))

        except sqlite3.Error as e:
            flash("Registration failed. Please try again.", 'error')
            print(f"Registration error: {e}")
        except Exception as e:
            flash("An unexpected error occurred.", 'error')
            print(f"Unexpected error: {e}")

    return render_template('register.html')

@app.route('/advocate_register', methods=['GET', 'POST'])
def advocate_register():
    """Advocate registration"""
    if request.method == 'POST':
        try:
            name = request.form.get('name', '').strip()
            email = request.form.get('email', '').strip().lower()
            password = request.form.get('password', '')
            specialization = request.form.get('specialization', '').strip()
            location = request.form.get('location', '').strip()
            consultation_fee = request.form.get('consultation_fee', '500').strip()
            
            if not all([name, email, password, specialization, location]):
                flash("All fields are required.", 'error')
                return render_template('advocate_register.html')
            
            if len(password) < 6:
                flash("Password must be at least 6 characters long.", 'error')
                return render_template('advocate_register.html')
            
            db = get_db()
            if db is None:
                flash("Database error. Please try again.", 'error')
                return render_template('advocate_register.html')
                
            cursor = db.cursor()
            
            # Check if email already exists
            cursor.execute("SELECT id FROM advocates WHERE email = ?", (email,))
            if cursor.fetchone():
                flash("Email address already registered as advocate.", 'error')
                return render_template('advocate_register.html')
            
            cursor.execute("SELECT id FROM users WHERE email = ?", (email,))
            if cursor.fetchone():
                flash("Email address already registered as user.", 'error')
                return render_template('advocate_register.html')
            
            hashed_password = bcrypt.generate_password_hash(password).decode('utf-8')
            
            cursor.execute(
                "INSERT INTO advocates (name, email, password, specialization, location, consultation_fee) VALUES (?, ?, ?, ?, ?, ?)",
                (name, email, hashed_password, specialization, location, float(consultation_fee))
            )
            db.commit()
             
            flash("Advocate registration successful! Please login.", 'success')
            return redirect(url_for('login'))
            
        except sqlite3.Error as e:
            flash("Registration failed. Please try again.", 'error')
            print(f"Advocate registration error: {e}")
        except Exception as e:
            flash("An unexpected error occurred.", 'error')
            print(f"Unexpected error: {e}")
    
    return render_template('advocate_register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    """Unified login for users, advocates, and admin"""
    if request.method == 'POST':
        try:
            email = request.form.get('username', '').strip().lower()
            password = request.form.get('password', '')
            role = request.form.get('login_as', 'user')
            
            if not email or not password:
                flash("Please enter both email and password.", 'error')
                return render_template('login.html')
            
            db = get_db()
            if db is None:
                flash("Database error. Please try again.", 'error')
                return render_template('login.html')
                
            cursor = db.cursor()
            user_data = None
            
            if role == 'user':
                cursor.execute("SELECT id, name, password FROM users WHERE email = ?", (email,))
                user_data = cursor.fetchone()
            elif role == 'advocate':
                cursor.execute("SELECT id, name, password FROM advocates WHERE email = ?", (email,))
                user_data = cursor.fetchone()
            elif role == 'admin':
                cursor.execute("SELECT id, password FROM admin WHERE username = ?", (email,))
                user_data = cursor.fetchone()
            else:
                flash("Invalid role selected.", 'error')
                return render_template('login.html')
            
            if user_data and bcrypt.check_password_hash(user_data[2], password):
                if role == 'user':
                    session['user_id'] = user_data[0]
                    session['user_name'] = user_data[1]
                    session['user_email'] = email
                    flash(f"Welcome back, {user_data[1]}!", 'success')
                    return redirect(url_for('user_dashboard'))
                elif role == 'advocate':
                    session['advocate_id'] = user_data[0]
                    session['advocate_name'] = user_data[1]
                    session['advocate_email'] = email
                    flash(f"Welcome back, {user_data[1]}!", 'success')
                    return redirect(url_for('advocate_dashboard'))
                elif role == 'admin':
                    session['admin_id'] = user_data[0]
                    session['admin_username'] = email
                    flash("Admin login successful!", 'success')
                    return redirect(url_for('admin_dashboard'))
            
            flash("Invalid email or password.", 'error')
            
        except Exception as e:
            flash("Login failed. Please try again.", 'error')
            print(f"Login error: {e}")
    
    return render_template('login.html')

@app.route('/admin_login', methods=['GET', 'POST'])
def admin_login():
    """Admin-specific login"""
    if request.method == 'POST':
        try:
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '')
            
            if not username or not password:
                flash("Please enter both username and password.", 'error')
                return render_template('admin_login.html')
            
            db = get_db()
            if db is None:
                flash("Database error. Please try again.", 'error')
                return render_template('admin_login.html')
                
            cursor = db.cursor()
            cursor.execute("SELECT id, password FROM admin WHERE username = ?", (username,))
            admin_data = cursor.fetchone()
            
            if admin_data and bcrypt.check_password_hash(admin_data[1], password):
                session['admin_id'] = admin_data[0]
                session['admin_username'] = username
                flash("Admin login successful!", 'success')
                return redirect(url_for('admin_dashboard'))
            
            flash("Invalid admin credentials.", 'error')
            
        except Exception as e:
            flash("Login failed. Please try again.", 'error')
            print(f"Admin login error: {e}")
    
    return render_template('admin_login.html')

@app.route('/user_dashboard')
def user_dashboard():
    """User dashboard"""
    if 'user_id' not in session:
        flash("Please login to access dashboard.", 'warning')
        return redirect(url_for('login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return render_template('dashboard.html', user_name=session.get('user_name'), appointments=[])
            
        cursor = db.cursor()
        cursor.execute("""
            SELECT b.id, a.name AS advocate_name, b.date, b.time, b.status
            FROM bookings b
            JOIN advocates a ON b.advocate_id = a.id
            WHERE b.user_id = ?
            ORDER BY b.date DESC, b.time DESC
            LIMIT 5
        """, (session['user_id'],))
        appointments = cursor.fetchall()
        
        return render_template('dashboard.html', 
                             user_name=session.get('user_name'), 
                             appointments=appointments)
                             
    except Exception as e:
        print(f"Dashboard error: {e}")
        return render_template('dashboard.html', 
                             user_name=session.get('user_name'), 
                             appointments=[])

@app.route('/advocate_dashboard')
def advocate_dashboard():
    """Advocate dashboard"""
    if 'advocate_id' not in session:
        flash("Please login to access dashboard.", 'warning')
        return redirect(url_for('login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return render_template('advocate_dashboard.html', 
                                 advocate_name=session.get('advocate_name'), 
                                 bookings=[], 
                                 avg_rating="N/A")
            
        cursor = db.cursor()
        cursor.execute("""
            SELECT b.id, u.name AS user_name, b.date, b.time, b.status, b.case_details
            FROM bookings b
            JOIN users u ON b.user_id = u.id
            WHERE b.advocate_id = ?
            ORDER BY b.date, b.time
        """, (session['advocate_id'],))
        bookings = cursor.fetchall()
        
        # Get average rating
        cursor.execute("SELECT AVG(rating) FROM ratings WHERE advocate_id = ?", 
                      (session['advocate_id'],))
        avg_rating_result = cursor.fetchone()[0]
        avg_rating = round(avg_rating_result, 1) if avg_rating_result else "No ratings yet"
        
        return render_template('advocate_dashboard.html', 
                             advocate_name=session.get('advocate_name'),
                             bookings=bookings,
                             avg_rating=avg_rating)
                             
    except Exception as e:
        print(f"Advocate dashboard error: {e}")
        return render_template('advocate_dashboard.html', 
                             advocate_name=session.get('advocate_name'),
                             bookings=[],
                             avg_rating="N/A")

@app.route('/admin_dashboard')
def admin_dashboard():
    """Admin dashboard"""
    if 'admin_id' not in session:
        flash("Please login as admin.", 'warning')
        return redirect(url_for('admin_login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return render_template('admin_dashboard.html', faqs=[], user_count=0, advocate_count=0)
            
        cursor = db.cursor()
        cursor.execute("SELECT * FROM faq ORDER BY id DESC")
        faqs = cursor.fetchall()
        
        cursor.execute("SELECT COUNT(*) FROM users")
        user_count = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM advocates")
        advocate_count = cursor.fetchone()[0]
        
        return render_template('admin_dashboard.html', 
                             faqs=faqs, 
                             user_count=user_count, 
                             advocate_count=advocate_count)
                             
    except Exception as e:
        print(f"Admin dashboard error: {e}")
        return render_template('admin_dashboard.html', faqs=[], user_count=0, advocate_count=0)

# --- Enhanced Admin Routes ---
@app.route('/admin/users')
def admin_users():
    """View all users (Admin only)"""
    if 'admin_id' not in session:
        flash("Admin access required.", 'error')
        return redirect(url_for('admin_login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('admin_dashboard'))
            
        cursor = db.cursor()
        cursor.execute("SELECT id, name, email, phone, created_at FROM users ORDER BY created_at DESC")
        users = cursor.fetchall()
        
        return render_template('admin_users.html', users=users)
        
    except Exception as e:
        print(f"Admin users error: {e}")
        flash("Error loading users.", 'error')
        return redirect(url_for('admin_dashboard'))

@app.route('/admin/advocates')
def admin_advocates():
    """View all advocates (Admin only)"""
    if 'admin_id' not in session:
        flash("Admin access required.", 'error')
        return redirect(url_for('admin_login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('admin_dashboard'))
            
        cursor = db.cursor()
        cursor.execute("""
            SELECT a.*, AVG(r.rating) as avg_rating, COUNT(r.id) as review_count
            FROM advocates a
            LEFT JOIN ratings r ON a.id = r.advocate_id
            GROUP BY a.id
            ORDER BY a.created_at DESC
        """)
        advocates = cursor.fetchall()
        
        return render_template('admin_advocates.html', advocates=advocates)
        
    except Exception as e:
        print(f"Admin advocates error: {e}")
        flash("Error loading advocates.", 'error')
        return redirect(url_for('admin_dashboard'))

@app.route('/admin/bookings')
def admin_bookings():
    """View all bookings (Admin only)"""
    if 'admin_id' not in session:
        flash("Admin access required.", 'error')
        return redirect(url_for('admin_login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('admin_dashboard'))
            
        cursor = db.cursor()
        cursor.execute("""
            SELECT b.*, u.name as user_name, a.name as advocate_name
            FROM bookings b
            JOIN users u ON b.user_id = u.id
            JOIN advocates a ON b.advocate_id = a.id
            ORDER BY b.created_at DESC
        """)
        bookings = cursor.fetchall()
        
        return render_template('admin_bookings.html', bookings=bookings)
        
    except Exception as e:
        print(f"Admin bookings error: {e}")
        flash("Error loading bookings.", 'error')
        return redirect(url_for('admin_dashboard'))
    
# --- Professional Chatbot Routes ---
@app.route('/chat')
def chat_home():
    """Main chat interface with session management"""
    if 'user_id' not in session:
        flash("Please login to use the AI Assistant.", 'warning')
        return redirect(url_for('login'))
    
    try:
        db = get_db()
        if db is None:
            return render_template('chatbot.html', sessions=[], current_session=None)
            
        cursor = db.cursor()
        
        # Get user's chat sessions
        cursor.execute("""
            SELECT cs.id, cs.title, cs.created_at, cs.updated_at, cs.is_favorite,
                   COUNT(cm.id) as message_count
            FROM chat_sessions cs
            LEFT JOIN chat_messages cm ON cs.id = cm.session_id
            WHERE cs.user_id = ?
            GROUP BY cs.id
            ORDER BY cs.updated_at DESC
        """, (session['user_id'],))
        
        sessions = cursor.fetchall()
        
        # Get latest session or create default
        current_session = None
        if sessions:
            current_session = sessions[0]
        else:
            # Create initial session
            cursor.execute("""
                INSERT INTO chat_sessions (user_id, title) 
                VALUES (?, 'Legal Consultation')
            """, (session['user_id'],))
            db.commit()
            current_session_id = cursor.lastrowid
            
            cursor.execute("""
                SELECT cs.id, cs.title, cs.created_at, cs.updated_at, cs.is_favorite,
                       COUNT(cm.id) as message_count
                FROM chat_sessions cs
                LEFT JOIN chat_messages cm ON cs.id = cm.session_id
                WHERE cs.id = ?
                GROUP BY cs.id
            """, (current_session_id,))
            current_session = cursor.fetchone()
            sessions = [current_session]
        
        return render_template('chatbot.html', sessions=sessions, current_session=current_session)
        
    except Exception as e:
        print(f"Chat home error: {e}")
        return render_template('chatbot.html', sessions=[], current_session=None)

@app.route('/api/chat/sessions', methods=['GET'])
def get_chat_sessions():
    """Get user's chat sessions"""
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    
    try:
        db = get_db()
        if db is None:
            return jsonify({'sessions': []})
            
        cursor = db.cursor()
        cursor.execute("""
            SELECT cs.id, cs.title, cs.created_at, cs.updated_at, cs.is_favorite,
                   COUNT(cm.id) as message_count
            FROM chat_sessions cs
            LEFT JOIN chat_messages cm ON cs.id = cm.session_id
            WHERE cs.user_id = ?
            GROUP BY cs.id
            ORDER BY cs.updated_at DESC
        """, (session['user_id'],))
        
        sessions = []
        for row in cursor.fetchall():
            sessions.append({
                'id': row['id'],
                'title': row['title'],
                'created_at': row['created_at'],
                'updated_at': row['updated_at'],
                'is_favorite': bool(row['is_favorite']),
                'message_count': row['message_count']
            })
        
        return jsonify({'sessions': sessions})
        
    except Exception as e:
        print(f"Get sessions error: {e}")
        return jsonify({'sessions': []})

@app.route('/api/chat/sessions', methods=['POST'])
def create_chat_session():
    """Create a new chat session"""
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    
    try:
        db = get_db()
        if db is None:
            return jsonify({'error': 'Database error'}), 500
            
        cursor = db.cursor()
        cursor.execute("""
            INSERT INTO chat_sessions (user_id, title) 
            VALUES (?, 'New Legal Consultation')
        """, (session['user_id'],))
        db.commit()
        
        session_id = cursor.lastrowid
        return jsonify({'success': True, 'session_id': session_id})
        
    except Exception as e:
        print(f"Create session error: {e}")
        return jsonify({'error': 'Failed to create session'}), 500

@app.route('/api/chat/sessions/<int:session_id>', methods=['DELETE'])
def delete_chat_session(session_id):
    """Delete a chat session"""
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    
    try:
        db = get_db()
        if db is None:
            return jsonify({'error': 'Database error'}), 500
            
        cursor = db.cursor()
        
        # Verify session belongs to user
        cursor.execute("SELECT id FROM chat_sessions WHERE id = ? AND user_id = ?", 
                      (session_id, session['user_id']))
        if not cursor.fetchone():
            return jsonify({'error': 'Session not found'}), 404
        
        cursor.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
        db.commit()
        
        return jsonify({'success': True})
        
    except Exception as e:
        print(f"Delete session error: {e}")
        return jsonify({'error': 'Failed to delete session'}), 500

@app.route('/api/chat/sessions/<int:session_id>/messages', methods=['GET'])
def get_chat_messages(session_id):
    """Get messages for a specific session"""
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    
    try:
        db = get_db()
        if db is None:
            return jsonify({'messages': []})
            
        cursor = db.cursor()
        
        # Verify session belongs to user
        cursor.execute("SELECT id FROM chat_sessions WHERE id = ? AND user_id = ?", 
                      (session_id, session['user_id']))
        if not cursor.fetchone():
            return jsonify({'error': 'Session not found'}), 404
        
        cursor.execute("""
            SELECT id, role, content, timestamp
            FROM chat_messages
            WHERE session_id = ?
            ORDER BY timestamp ASC
        """, (session_id,))
        
        messages = []
        for row in cursor.fetchall():
            messages.append({
                'id': row['id'],
                'role': row['role'],
                'content': row['content'],
                'timestamp': row['timestamp']
            })
        
        return jsonify({'messages': messages})
        
    except Exception as e:
        print(f"Get messages error: {e}")
        return jsonify({'messages': []})

@app.route('/api/chat/sessions/<int:session_id>/favorite', methods=['POST'])
def toggle_favorite_session(session_id):
    """Toggle favorite status for a session"""
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    
    try:
        db = get_db()
        if db is None:
            return jsonify({'error': 'Database error'}), 500
            
        cursor = db.cursor()
        
        # Verify session belongs to user and get current favorite status
        cursor.execute("SELECT is_favorite FROM chat_sessions WHERE id = ? AND user_id = ?", 
                      (session_id, session['user_id']))
        session_data = cursor.fetchone()
        
        if not session_data:
            return jsonify({'error': 'Session not found'}), 404
        
        new_favorite = not bool(session_data['is_favorite'])
        cursor.execute("UPDATE chat_sessions SET is_favorite = ? WHERE id = ?", 
                      (new_favorite, session_id))
        db.commit()
        
        return jsonify({'success': True, 'is_favorite': new_favorite})
        
    except Exception as e:
        print(f"Toggle favorite error: {e}")
        return jsonify({'error': 'Failed to update favorite'}), 500

@app.route('/api/chat/send', methods=['POST'])
def send_chat_message():
    """Send a message in a chat session"""
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    
    try:
        data = request.json
        message = data.get('message', '').strip()
        session_id = data.get('session_id')
        
        if not message:
            return jsonify({'error': 'Message is required'}), 400
        
        db = get_db()
        if db is None:
            return jsonify({'error': 'Database error'}), 500
            
        cursor = db.cursor()
        
        # Verify session belongs to user
        cursor.execute("SELECT id, title FROM chat_sessions WHERE id = ? AND user_id = ?", 
                      (session_id, session['user_id']))
        session_data = cursor.fetchone()
        
        if not session_data:
            return jsonify({'error': 'Session not found'}), 404
        
        # Generate or update session title based on first message
        if session_data['title'] == 'New Legal Consultation':
            new_title = generate_chat_title(message)
            cursor.execute("UPDATE chat_sessions SET title = ? WHERE id = ?", 
                          (new_title, session_id))
        
        # Store user message
        cursor.execute("""
            INSERT INTO chat_messages (session_id, role, content)
            VALUES (?, 'user', ?)
        """, (session_id, message))
        
        # Get AI response using enhanced chatbot
        ai_response = get_enhanced_chatbot_response(message, session_id)
        
        # Store AI response
        cursor.execute("""
            INSERT INTO chat_messages (session_id, role, content)
            VALUES (?, 'assistant', ?)
        """, (session_id, ai_response))
        
        # Update session timestamp
        cursor.execute("UPDATE chat_sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", 
                      (session_id,))
        
        db.commit()
        
        return jsonify({
            'success': True,
            'response': ai_response,
            'message_id': cursor.lastrowid
        })
        
    except Exception as e:
        print(f"Send message error: {e}")
        return jsonify({'error': 'Failed to send message'}), 500

@app.route('/api/chat/search', methods=['GET'])
def search_chats():
    """Search through chat messages"""
    if 'user_id' not in session:
        return jsonify({'error': 'Authentication required'}), 401
    
    try:
        query = request.args.get('q', '').strip()
        if not query:
            return jsonify({'results': []})
        
        db = get_db()
        if db is None:
            return jsonify({'results': []})
            
        cursor = db.cursor()
        
        cursor.execute("""
            SELECT cm.content, cm.role, cm.timestamp, cs.title as session_title
            FROM chat_messages cm
            JOIN chat_sessions cs ON cm.session_id = cs.id
            WHERE cs.user_id = ? AND cm.content LIKE ?
            ORDER BY cm.timestamp DESC
            LIMIT 20
        """, (session['user_id'], f'%{query}%'))
        
        results = []
        for row in cursor.fetchall():
            results.append({
                'content': row['content'],
                'role': row['role'],
                'timestamp': row['timestamp'],
                'session_title': row['session_title']
            })
        
        return jsonify({'results': results})
        
    except Exception as e:
        print(f"Search chats error: {e}")
        return jsonify({'results': []})

# Keep the old chatbot route for backward compatibility
@app.route('/chatbot_page')
def chatbot_page():
    """Legacy chatbot route - redirect to new chat interface"""
    flash("Our AI Assistant has been upgraded! Redirecting to the new interface.", 'info')
    return redirect(url_for('chat_home'))

@app.route('/get_response', methods=['POST'])
def get_response():
    """Legacy chatbot response endpoint"""
    if 'user_id' not in session:
        return jsonify({'response': "Please login to use the chatbot."})

    try:
        user_query = request.json.get('message', '').strip()
        if not user_query:
            return jsonify({'response': "Please enter a question."})

        response = get_enhanced_chatbot_response(user_query)
        
        # Store in legacy chats table for backward compatibility
        db = get_db()
        if db is not None:
            cursor = db.cursor()
            cursor.execute("INSERT INTO chats (user_id, message, response) VALUES (?, ?, ?)",
                          (session['user_id'], user_query, response))
            db.commit()

        return jsonify({'response': response})
        
    except Exception as e:
        print(f"Chat response error: {e}")
        return jsonify({'response': "Error processing your request. Please try again."})
    
# --- Advocate Listing and Booking ---
@app.route('/advocates')
def advocates_list():
    """List all advocates with ratings"""
    try:
        db = get_db()
        if db is None:
            return render_template('advocates.html', advocates=[])
            
        cursor = db.cursor()
        cursor.execute("""
            SELECT a.id, a.name, a.specialization, a.location, a.experience_years,
                   AVG(r.rating) as avg_rating
            FROM advocates a
            LEFT JOIN ratings r ON a.id = r.advocate_id
            WHERE a.is_available = 1
            GROUP BY a.id
        """)
        advocates = cursor.fetchall()
        
        # Process ratings
        advocates_with_ratings = []
        for advocate in advocates:
            adv_dict = dict(advocate)
            adv_dict['avg_rating'] = round(adv_dict['avg_rating'], 1) if adv_dict['avg_rating'] else 0
            advocates_with_ratings.append(adv_dict)
        
        return render_template('advocates.html', advocates=advocates_with_ratings)
        
    except Exception as e:
        print(f"Advocates list error: {e}")
        return render_template('advocates.html', advocates=[])

@app.route('/book_advocate/<int:advocate_id>', methods=['GET', 'POST'])
def book_advocate(advocate_id):
    """Book an advocate"""
    if 'user_id' not in session:
        flash("Please login to book an advocate.", 'warning')
        return redirect(url_for('login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('advocates_list'))
            
        cursor = db.cursor()
        cursor.execute("SELECT id, name, specialization, location, consultation_fee FROM advocates WHERE id = ?", (advocate_id,))
        advocate = cursor.fetchone()
        
        if not advocate:
            flash("Advocate not found.", 'error')
            return redirect(url_for('advocates_list'))
        
        if request.method == 'POST':
            date = request.form.get('date', '').strip()
            time = request.form.get('time', '').strip()
            case_details = request.form.get('case_details', '').strip()
            
            if not date or not time:
                flash("Please select both date and time.", 'error')
                return render_template('book_advocate.html', advocate=advocate, advocate_id=advocate_id)
            
            # Check if advocate is available at that time
            cursor.execute("""
                SELECT id FROM bookings 
                WHERE advocate_id = ? AND date = ? AND time = ? AND status IN ('pending', 'confirmed')
            """, (advocate_id, date, time))
            
            if cursor.fetchone():
                flash("This time slot is already booked. Please choose another time.", 'error')
                return render_template('book_advocate.html', advocate=advocate, advocate_id=advocate_id)
            
            # Create booking
            cursor.execute("""
                INSERT INTO bookings (user_id, advocate_id, date, time, case_details, status)
                VALUES (?, ?, ?, ?, ?, 'pending')
            """, (session['user_id'], advocate_id, date, time, case_details))
            db.commit()
            
            flash(f"Booking request sent to {advocate['name']}. You will receive a confirmation soon.", 'success')
            return redirect(url_for('user_bookings'))
        
        return render_template('book_advocate.html', advocate=advocate, advocate_id=advocate_id)
        
    except Exception as e:
        print(f"Book advocate error: {e}")
        flash("Booking failed. Please try again.", 'error')
        return redirect(url_for('advocates_list'))

@app.route('/user_bookings')
def user_bookings():
    """User's booking history"""
    if 'user_id' not in session:
        flash("Please login to view bookings.", 'warning')
        return redirect(url_for('login'))
    
    try:
        db = get_db()
        if db is None:
            return render_template('user_bookings.html', bookings=[])
            
        cursor = db.cursor()
        cursor.execute("""
            SELECT b.id as booking_id, a.name AS advocate_name, b.date, b.time, 
                   b.status, b.case_details, r.id IS NOT NULL as has_review
            FROM bookings b
            JOIN advocates a ON b.advocate_id = a.id
            LEFT JOIN ratings r ON b.id = r.booking_id
            WHERE b.user_id = ?
            ORDER BY b.date DESC, b.time DESC
        """, (session['user_id'],))
        
        bookings = cursor.fetchall()
        return render_template('user_bookings.html', bookings=bookings)
        
    except Exception as e:
        print(f"User bookings error: {e}")
        return render_template('user_bookings.html', bookings=[])

# --- Payment Routes ---
@app.route('/payment/<int:booking_id>')
def payment(booking_id):
    """Payment page"""
    if 'user_id' not in session:
        flash("Please login to make payment.", 'warning')
        return redirect(url_for('login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('user_bookings'))
            
        cursor = db.cursor()
        cursor.execute("""
            SELECT b.*, a.name as advocate_name, a.consultation_fee
            FROM bookings b
            JOIN advocates a ON b.advocate_id = a.id
            WHERE b.id = ? AND b.user_id = ?
        """, (booking_id, session['user_id']))
        
        booking = cursor.fetchone()
        
        if not booking:
            flash("Booking not found.", 'error')
            return redirect(url_for('user_bookings'))
        
        if booking['status'] != 'confirmed':
            flash("Booking must be confirmed before payment.", 'error')
            return redirect(url_for('user_bookings'))
        
        return render_template('payment.html', 
                             booking=booking,
                             amount=booking['consultation_fee'])
        
    except Exception as e:
        print(f"Payment page error: {e}")
        flash("Error loading payment page.", 'error')
        return redirect(url_for('user_bookings'))

@app.route('/process_payment/<int:booking_id>', methods=['POST'])
def process_payment(booking_id):
    """Process payment - SIMULATED (no real payment gateway)"""
    if 'user_id' not in session:
        flash("Please login to make payment.", 'error')
        return redirect(url_for('login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('user_bookings'))
            
        cursor = db.cursor()
        
        # Verify booking exists and belongs to user
        cursor.execute("""
            SELECT b.*, a.consultation_fee 
            FROM bookings b 
            JOIN advocates a ON b.advocate_id = a.id 
            WHERE b.id = ? AND b.user_id = ? AND b.status = 'confirmed'
        """, (booking_id, session['user_id']))
        
        booking = cursor.fetchone()
        if not booking:
            flash("Invalid booking.", 'error')
            return redirect(url_for('user_bookings'))
        
        amount = booking['consultation_fee']
        
        # Update booking status to paid
        cursor.execute("UPDATE bookings SET status = 'paid' WHERE id = ?", (booking_id,))
        
        # Create payment record
        transaction_id = f"txn_{datetime.now().strftime('%Y%m%d%H%M%S')}_{session['user_id']}"
        cursor.execute("""
            INSERT INTO payments (booking_id, amount, status, transaction_id)
            VALUES (?, ?, 'completed', ?)
        """, (booking_id, amount, transaction_id))
        
        db.commit()
        
        flash(f"Payment of ₹{amount} processed successfully! Transaction ID: {transaction_id}", 'success')
        return redirect(url_for('payment_success', booking_id=booking_id))
        
    except Exception as e:
        print(f"Payment processing error: {e}")
        flash("Payment processing failed. Please try again.", 'error')
        return redirect(url_for('user_bookings'))

@app.route('/payment_success/<int:booking_id>')
def payment_success(booking_id):
    """Payment success page"""
    if 'user_id' not in session:
        flash("Please login.", 'warning')
        return redirect(url_for('login'))
    
    try:
        db = get_db()
        if db is None:
            return render_template('payment_success.html', booking_id=booking_id, amount=0, transaction_id="N/A")
            
        cursor = db.cursor()
        cursor.execute("SELECT amount, transaction_id FROM payments WHERE booking_id = ?", (booking_id,))
        payment = cursor.fetchone()
        
        if payment:
            amount = payment['amount']
            transaction_id = payment['transaction_id']
        else:
            amount = 0
            transaction_id = "N/A"
        
        return render_template('payment_success.html', 
                             booking_id=booking_id, 
                             amount=amount,
                             transaction_id=transaction_id)
        
    except Exception as e:
        print(f"Payment success error: {e}")
        return render_template('payment_success.html', booking_id=booking_id, amount=0, transaction_id="N/A")
    
# --- Profile Management ---
@app.route('/profile')
def profile():
    """User profile"""
    if 'user_id' not in session:
        flash("Please login.", 'warning')
        return redirect(url_for('login'))
    
    try:
        db = get_db()
        if db is None:
            return render_template('profile.html', user={})
            
        cursor = db.cursor()
        cursor.execute("SELECT id, name, email, phone FROM users WHERE id = ?", (session['user_id'],))
        user = cursor.fetchone()
        
        return render_template('profile.html', user=user)
        
    except Exception as e:
        print(f"Profile error: {e}")
        return render_template('profile.html', user={})

@app.route('/update_profile', methods=['POST'])
def update_profile():
    """Update user profile"""
    if 'user_id' not in session:
        flash("Please login.", 'warning')
        return redirect(url_for('login'))
    
    try:
        name = request.form.get('name', '').strip()
        phone = request.form.get('phone', '').strip()
        new_password = request.form.get('new_password', '').strip()
        
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('profile'))
            
        cursor = db.cursor()
        
        updates = []
        params = []
        
        if name:
            updates.append("name = ?")
            params.append(name)
            session['user_name'] = name
        
        if phone:
            updates.append("phone = ?")
            params.append(phone)
        
        if new_password:
            if len(new_password) < 6:
                flash("Password must be at least 6 characters.", 'error')
                return redirect(url_for('profile'))
            hashed_password = bcrypt.generate_password_hash(new_password).decode('utf-8')
            updates.append("password = ?")
            params.append(hashed_password)
        
        if updates:
            params.append(session['user_id'])
            query = f"UPDATE users SET {', '.join(updates)} WHERE id = ?"
            cursor.execute(query, params)
            db.commit()
            flash("Profile updated successfully!", 'success')
        else:
            flash("No changes made.", 'info')
        
        return redirect(url_for('profile'))
        
    except Exception as e:
        print(f"Profile update error: {e}")
        flash("Profile update failed.", 'error')
        return redirect(url_for('profile'))

# --- Advocate Profile Routes ---
@app.route('/advocate_profile/<int:advocate_id>')
def advocate_profile(advocate_id):
    """Advocate public profile"""
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('advocates_list'))
            
        cursor = db.cursor()
        
        # Get advocate details
        cursor.execute("SELECT * FROM advocates WHERE id = ?", (advocate_id,))
        advocate = cursor.fetchone()
        
        if not advocate:
            flash("Advocate not found.", 'error')
            return redirect(url_for('advocates_list'))
        
        # Get reviews
        cursor.execute("""
            SELECT r.rating, r.review, u.name as user_name, r.timestamp
            FROM ratings r
            JOIN users u ON r.user_id = u.id
            WHERE r.advocate_id = ?
            ORDER BY r.timestamp DESC
        """, (advocate_id,))
        reviews = cursor.fetchall()
        
        # Get average rating
        cursor.execute("SELECT AVG(rating) FROM ratings WHERE advocate_id = ?", (advocate_id,))
        avg_rating_result = cursor.fetchone()[0]
        avg_rating = round(avg_rating_result, 1) if avg_rating_result else 0
        
        is_my_profile = 'advocate_id' in session and session['advocate_id'] == advocate_id
        
        return render_template('advocate_profile.html',
                             advocate=advocate,
                             reviews=reviews,
                             avg_rating=avg_rating,
                             is_my_profile=is_my_profile)
        
    except Exception as e:
        print(f"Advocate profile error: {e}")
        flash("Error loading profile.", 'error')
        return redirect(url_for('advocates_list'))
    
@app.route('/edit_advocate_profile')
def edit_advocate_profile():
    """Show edit profile form for advocate"""
    if 'advocate_id' not in session:
        flash("Please login.", 'warning')
        return redirect(url_for('login'))
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT * FROM advocates WHERE id = ?", (session['advocate_id'],))
    advocate = cursor.fetchone()
    return render_template('edit_advocate_profile.html', advocate=advocate)

@app.route('/update_advocate_profile', methods=['POST'])
def update_advocate_profile():
    """Update advocate profile"""
    if 'advocate_id' not in session:
        flash("Please login.", 'warning')
        return redirect(url_for('login'))
    
    try:
        name = request.form.get('name', '').strip()
        specialization = request.form.get('specialization', '').strip()
        location = request.form.get('location', '').strip()
        experience = request.form.get('experience_years', '0').strip()
        consultation_fee = request.form.get('consultation_fee', '500').strip()
        
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('advocate_profile', advocate_id=session['advocate_id']))
            
        cursor = db.cursor()
        
        cursor.execute("""
            UPDATE advocates 
            SET name = ?, specialization = ?, location = ?, experience_years = ?, consultation_fee = ?
            WHERE id = ?
        """, (name, specialization, location, int(experience), float(consultation_fee), session['advocate_id']))
        
        db.commit()
        
        # Update session name
        session['advocate_name'] = name
        
        flash("Profile updated successfully!", 'success')
        return redirect(url_for('advocate_profile', advocate_id=session['advocate_id']))
        
    except Exception as e:
        print(f"Advocate profile update error: {e}")
        flash("Profile update failed.", 'error')
        return redirect(url_for('advocate_profile', advocate_id=session['advocate_id']))

# --- Booking Management Routes ---
@app.route('/confirm_booking', methods=['POST'])
def confirm_booking():
    """Advocate confirms a booking"""
    if 'advocate_id' not in session:
        flash("Please login.", 'warning')
        return redirect(url_for('login'))
    
    try:
        booking_id = request.form.get('booking_id')
        if not booking_id:
            flash("Invalid booking ID.", 'error')
            return redirect(url_for('advocate_dashboard'))
        
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('advocate_dashboard'))
            
        cursor = db.cursor()
        
        # Verify the booking belongs to this advocate
        cursor.execute("SELECT id FROM bookings WHERE id = ? AND advocate_id = ?", 
                      (booking_id, session['advocate_id']))
        if not cursor.fetchone():
            flash("Booking not found or unauthorized.", 'error')
            return redirect(url_for('advocate_dashboard'))
        
        cursor.execute("UPDATE bookings SET status = 'confirmed' WHERE id = ?", (booking_id,))
        db.commit()
        
        flash("Booking confirmed successfully!", 'success')
        return redirect(url_for('advocate_dashboard'))
        
    except Exception as e:
        print(f"Confirm booking error: {e}")
        flash("Failed to confirm booking.", 'error')
        return redirect(url_for('advocate_dashboard'))

@app.route('/reject_booking', methods=['POST'])
def reject_booking():
    """Advocate rejects a booking"""
    if 'advocate_id' not in session:
        flash("Please login.", 'warning')
        return redirect(url_for('login'))
    
    try:
        booking_id = request.form.get('booking_id')
        if not booking_id:
            flash("Invalid booking ID.", 'error')
            return redirect(url_for('advocate_dashboard'))
        
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('advocate_dashboard'))
            
        cursor = db.cursor()
        
        # Verify the booking belongs to this advocate
        cursor.execute("SELECT id FROM bookings WHERE id = ? AND advocate_id = ?", 
                      (booking_id, session['advocate_id']))
        if not cursor.fetchone():
            flash("Booking not found or unauthorized.", 'error')
            return redirect(url_for('advocate_dashboard'))
        
        cursor.execute("UPDATE bookings SET status = 'rejected' WHERE id = ?", (booking_id,))
        db.commit()
        
        flash("Booking rejected.", 'warning')
        return redirect(url_for('advocate_dashboard'))
        
    except Exception as e:
        print(f"Reject booking error: {e}")
        flash("Failed to reject booking.", 'error')
        return redirect(url_for('advocate_dashboard'))

# --- Review Routes ---
@app.route('/leave_review/<int:booking_id>', methods=['GET', 'POST'])
def leave_review(booking_id):
    """Leave a review for a completed booking"""
    if 'user_id' not in session:
        flash("Please login to leave a review.", 'warning')
        return redirect(url_for('login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('user_bookings'))
            
        cursor = db.cursor()
        
        # Verify the booking belongs to the user and is paid
        cursor.execute("""
            SELECT b.*, a.name as advocate_name 
            FROM bookings b 
            JOIN advocates a ON b.advocate_id = a.id 
            WHERE b.id = ? AND b.user_id = ? AND b.status = 'paid'
        """, (booking_id, session['user_id']))
        
        booking = cursor.fetchone()
        if not booking:
            flash("Invalid booking or booking not available for review.", 'error')
            return redirect(url_for('user_bookings'))
        
        # Check if review already exists
        cursor.execute("SELECT id FROM ratings WHERE booking_id = ?", (booking_id,))
        if cursor.fetchone():
            flash("You have already reviewed this booking.", 'warning')
            return redirect(url_for('user_bookings'))
        
        if request.method == 'POST':
            rating = request.form.get('rating', '').strip()
            review_text = request.form.get('review', '').strip()
            
            if not rating or not rating.isdigit() or not (1 <= int(rating) <= 5):
                flash("Please provide a valid rating between 1 and 5.", 'error')
                return render_template('leave_review.html', booking=booking)
            
            rating = int(rating)
            
            cursor.execute("""
                INSERT INTO ratings (booking_id, advocate_id, user_id, rating, review)
                VALUES (?, ?, ?, ?, ?)
            """, (booking_id, booking['advocate_id'], session['user_id'], rating, review_text))
            
            db.commit()
            flash("Thank you for your review!", 'success')
            return redirect(url_for('user_bookings'))
        
        return render_template('leave_review.html', booking=booking)
        
    except Exception as e:
        print(f"Leave review error: {e}")
        flash("Failed to submit review.", 'error')
        return redirect(url_for('user_bookings'))

# --- Admin Management Routes ---
@app.route('/add_faq', methods=['POST'])
def add_faq():
    """Add new FAQ (Admin only)"""
    if 'admin_id' not in session:
        flash("Admin access required.", 'error')
        return redirect(url_for('admin_login'))
    
    try:
        question = request.form.get('question', '').strip()
        answer = request.form.get('answer', '').strip()
        
        if not question or not answer:
            flash("Both question and answer are required.", 'error')
            return redirect(url_for('admin_dashboard'))
        
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('admin_dashboard'))
            
        cursor = db.cursor()
        
        cursor.execute("INSERT INTO faq (question, answer) VALUES (?, ?)", (question, answer))
        db.commit()
        
        flash("FAQ added successfully!", 'success')
        return redirect(url_for('admin_dashboard'))
        
    except sqlite3.IntegrityError:
        flash("FAQ with this question already exists.", 'error')
        return redirect(url_for('admin_dashboard'))
    except Exception as e:
        print(f"Add FAQ error: {e}")
        flash("Failed to add FAQ.", 'error')
        return redirect(url_for('admin_dashboard'))

@app.route('/delete_faq/<int:faq_id>')
def delete_faq(faq_id):
    """Delete FAQ (Admin only)"""
    if 'admin_id' not in session:
        flash("Admin access required.", 'error')
        return redirect(url_for('admin_login'))
    
    try:
        db = get_db()
        if db is None:
            flash("Database error.", 'error')
            return redirect(url_for('admin_dashboard'))
            
        cursor = db.cursor()
        cursor.execute("DELETE FROM faq WHERE id = ?", (faq_id,))
        db.commit()
        
        flash("FAQ deleted successfully!", 'success')
        return redirect(url_for('admin_dashboard'))
        
    except Exception as e:
        print(f"Delete FAQ error: {e}")
        flash("Failed to delete FAQ.", 'error')
        return redirect(url_for('admin_dashboard'))

# --- Logout Routes ---
@app.route('/logout')
def logout():
    """Logout user/advocate"""
    session.clear()
    flash("You have been logged out successfully.", 'info')
    return redirect(url_for('home'))

@app.route('/admin_logout')
def admin_logout():
    """Logout admin"""
    session.clear()
    flash("Admin logged out successfully.", 'info')
    return redirect(url_for('admin_login'))

# --- Error Handlers ---
@app.errorhandler(404)
def not_found_error(error):
    return render_template('404.html'), 404

@app.errorhandler(500)
def internal_error(error):
    db = get_db()
    if db is not None:
        db.rollback()
    return render_template('500.html'), 500

# --- Application Startup ---
if __name__ == '__main__':
    # Initialize database if it doesn't exist
    if not os.path.exists(DB_NAME):
        print("Initializing database...")
        with app.app_context():  # <-- This line is the fix!
            init_db()
    else:
        print("Database already exists.")
    
    # Run the application
    print("Starting LegalMate application...")
    app.run(debug=True, host='0.0.0.0', port=5000)
