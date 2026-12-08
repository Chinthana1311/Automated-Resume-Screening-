import os
import re
import sqlite3
import uuid
import smtplib

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    send_from_directory,
    session,
    flash,
    url_for
)
from werkzeug.utils import secure_filename
from PyPDF2 import PdfReader
from email.mime.text import MIMEText

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "skillsync-secret-key-2026")

# -------- UPLOAD CONFIG --------
UPLOAD_FOLDER = "uploads"
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# -------- EMAIL CONFIG --------
def _load_env_file(env_path=".env"):
    """Load key=value pairs from a local .env file into os.environ if unset."""
    full_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), env_path)
    if not os.path.isfile(full_path):
        return
    with open(full_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, value)


_load_env_file()

DEFAULT_SENDER_EMAIL = "chinthana10ap@gmail.com"
SENDER_EMAIL = (os.environ.get("SENDER_EMAIL") or DEFAULT_SENDER_EMAIL).strip()
SENDER_PASSWORD = (os.environ.get("SENDER_PASSWORD") or "").replace(" ", "").strip()

COMPANY_NAME = "ABC Technologies"
JOB_TITLE = "Software Developer Intern"

# -------- DATABASE --------
def get_db():
    conn = sqlite3.connect("database.db")
    conn.row_factory = sqlite3.Row
    return conn


def create_tables():
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS student(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            email TEXT,
            education TEXT,
            year TEXT,
            resume TEXT,
            shortlisted INTEGER DEFAULT 0,
            phone TEXT,
            city TEXT,
            district TEXT,
            state TEXT,
            nationality TEXT,
            experience TEXT,
            linkedin TEXT,
            github TEXT,
            portfolio TEXT
        )
    """)

    # Safe dynamic schema migration for existing databases
    cur.execute("PRAGMA table_info(student)")
    existing_cols = [row["name"] for row in cur.fetchall()]
    new_cols = [
        ("phone", "TEXT"),
        ("city", "TEXT"),
        ("district", "TEXT"),
        ("state", "TEXT"),
        ("nationality", "TEXT"),
        ("experience", "TEXT"),
        ("linkedin", "TEXT"),
        ("github", "TEXT"),
        ("portfolio", "TEXT")
    ]
    for col_name, col_type in new_cols:
        if col_name not in existing_cols:
            cur.execute(f"ALTER TABLE student ADD COLUMN {col_name} {col_type}")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS skills(
            student_id INTEGER,
            skill TEXT
        )
    """)

    conn.commit()
    conn.close()


create_tables()


# Helper function to get student skills
def get_student_skills(cur, student_id):
    cur.execute("SELECT skill FROM skills WHERE student_id = ?", (student_id,))
    return [row["skill"] for row in cur.fetchall()]


# Helper to convert student db row to standard dictionary
def student_row_to_dict(r, cand_skills):
    return {
        "id": r["id"],
        "name": r["name"],
        "email": r["email"],
        "resume": r["resume"],
        "shortlisted": r["shortlisted"],
        "education": r["education"] or "Not Specified",
        "year": r["year"] or "N/A",
        "phone": r["phone"] or "",
        "city": r["city"] or "",
        "district": r["district"] or "",
        "state": r["state"] or "",
        "nationality": r["nationality"] or "",
        "experience": r["experience"] or "0-2 Years",
        "linkedin": r["linkedin"] or "",
        "github": r["github"] or "",
        "portfolio": r["portfolio"] or "",
        "skills": cand_skills
    }


# -------- HOME --------
@app.route("/")
def index():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) as count FROM student")
    total_students = cur.fetchone()["count"]
    cur.execute("SELECT COUNT(*) as count FROM student WHERE shortlisted = 1")
    total_shortlisted = cur.fetchone()["count"]
    conn.close()

    return render_template(
        "index.html",
        total_students=total_students,
        total_shortlisted=total_shortlisted
    )


# -------- RECRUITER LOGIN --------
@app.route("/recruiter", methods=["GET", "POST"])
def recruiter_login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()

        if username == "admin" and password == "admin":
            session['logged_in'] = True
            session['user'] = "Recruiter Admin"
            session['skill_input'] = ''
            flash("Welcome back! Logged in successfully as Recruiter.", "success")
            return redirect(url_for("dashboard"))
        else:
            flash("Invalid credentials. For demo access, use admin / admin.", "danger")

    return render_template("recruiter_login.html")


# -------- LOGOUT --------
@app.route("/logout")
def logout():
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("index"))


# -------- DASHBOARD --------
@app.route("/dashboard", methods=["GET", "POST"])
def dashboard():
    results = []
    message = ""
    skill_input = ""

    conn = get_db()
    cur = conn.cursor()

    # Get overall statistics
    cur.execute("SELECT COUNT(*) as count FROM student")
    total_students = cur.fetchone()["count"]

    cur.execute("SELECT COUNT(*) as count FROM student WHERE shortlisted = 1")
    shortlisted_count = cur.fetchone()["count"]

    # Get top distinct skills available in database
    cur.execute("""
        SELECT skill, COUNT(*) as cnt 
        FROM skills 
        GROUP BY skill 
        ORDER BY cnt DESC 
        LIMIT 12
    """)
    popular_skills = [row["skill"] for row in cur.fetchall()]
    if not popular_skills:
        popular_skills = ["python", "java", "sql", "javascript", "react", "flask", "html", "css"]

    if request.method == "POST":
        skill_input = request.form.get("skill", "").strip().lower()
        session['skill_input'] = skill_input
    else:
        skill_input = request.args.get('skill', session.get('skill_input', '')).strip().lower()
        if skill_input:
            session['skill_input'] = skill_input

    if skill_input:
        skills = [s.strip() for s in skill_input.split(",") if s.strip()]
        if skills:
            placeholders = ",".join(["?"] * len(skills))
            cur.execute(f"""
                SELECT DISTINCT student.*
                FROM student
                JOIN skills ON student.id = skills.student_id
                WHERE LOWER(skills.skill) IN ({placeholders})
            """, skills)

            raw_results = cur.fetchall()

            for r in raw_results:
                cand_skills = get_student_skills(cur, r["id"])
                results.append(student_row_to_dict(r, cand_skills))

            if len(results) == 0:
                message = f"No candidates found matching '{skill_input}'."
    else:
        # Default view: show all recent candidates if no search query
        cur.execute("""
            SELECT *
            FROM student
            ORDER BY id DESC
        """)
        raw_results = cur.fetchall()
        for r in raw_results:
            cand_skills = get_student_skills(cur, r["id"])
            results.append(student_row_to_dict(r, cand_skills))

    conn.close()

    return render_template(
        "recruiter_dashboard.html",
        results=results,
        message=message,
        count=len(results),
        skill_input=skill_input,
        total_students=total_students,
        shortlisted_count=shortlisted_count,
        popular_skills=popular_skills
    )


# -------- CANDIDATE EDIT (RECRUITER ACCESS) --------
@app.route("/candidate/edit/<int:id>", methods=["GET", "POST"])
def edit_candidate(id):
    conn = get_db()
    cur = conn.cursor()

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        edu = request.form.get("education", "").strip()
        year = request.form.get("year", "").strip()
        experience = request.form.get("experience", "").strip()

        city = request.form.get("city", "").strip()
        district = request.form.get("district", "").strip()
        state = request.form.get("state", "").strip()
        nationality = request.form.get("nationality", "").strip()

        linkedin = request.form.get("linkedin", "").strip()
        github = request.form.get("github", "").strip()
        portfolio = request.form.get("portfolio", "").strip()

        # Check if replacement resume was uploaded
        resume_file = request.files.get("resume")
        if resume_file and resume_file.filename and resume_file.filename.lower().endswith(".pdf"):
            filename = str(uuid.uuid4()) + "_" + secure_filename(resume_file.filename)
            path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
            resume_file.save(path)

            cur.execute("""
                UPDATE student SET
                    name = ?, email = ?, phone = ?, education = ?, year = ?, experience = ?,
                    city = ?, district = ?, state = ?, nationality = ?,
                    linkedin = ?, github = ?, portfolio = ?, resume = ?
                WHERE id = ?
            """, (
                name, email, phone, edu, year, experience,
                city, district, state, nationality,
                linkedin, github, portfolio, filename, id
            ))

            # Re-parse skills from new PDF
            try:
                reader = PdfReader(path)
                text = ""
                for page in reader.pages:
                    if page.extract_text():
                        text += " " + page.extract_text().lower()
                words = set(re.sub(r"[^a-z0-9\+\#\s]", " ", text).split())
                SKILL_DICTIONARY = {
                    "python", "linux", "frontend", "backend", "ui", "ux",
                    "uiux", "cpp", "c++", "c", "devops", "networking",
                    "java", "sql", "html", "css", "javascript", "js", "flask",
                    "django", "react", "node", "nodejs", "aws", "docker", "git",
                    "machine learning", "data science", "ai", "figma"
                }
                cur.execute("DELETE FROM skills WHERE student_id = ?", (id,))
                for w in words:
                    if w in SKILL_DICTIONARY:
                        cur.execute("INSERT INTO skills VALUES (?, ?)", (id, w))
                if "machine learning" in text:
                    cur.execute("INSERT INTO skills VALUES (?, ?)", (id, "machine learning"))
                if "data science" in text:
                    cur.execute("INSERT INTO skills VALUES (?, ?)", (id, "data science"))
                if "c++" in text or "cpp" in text:
                    cur.execute("INSERT INTO skills VALUES (?, ?)", (id, "c++"))
            except Exception as e:
                print("Error re-parsing PDF:", e)
        else:
            cur.execute("""
                UPDATE student SET
                    name = ?, email = ?, phone = ?, education = ?, year = ?, experience = ?,
                    city = ?, district = ?, state = ?, nationality = ?,
                    linkedin = ?, github = ?, portfolio = ?
                WHERE id = ?
            """, (
                name, email, phone, edu, year, experience,
                city, district, state, nationality,
                linkedin, github, portfolio, id
            ))

        conn.commit()
        conn.close()

        flash(f"Candidate profile for '{name}' updated successfully!", "success")
        return redirect(url_for("dashboard") + f"#candidate-{id}")

    cur.execute("SELECT * FROM student WHERE id = ?", (id,))
    candidate = cur.fetchone()
    if not candidate:
        conn.close()
        flash("Candidate not found.", "danger")
        return redirect(url_for("dashboard"))

    cand_skills = get_student_skills(cur, id)
    candidate_data = student_row_to_dict(candidate, cand_skills)
    conn.close()

    return render_template("candidate_edit.html", candidate=candidate_data)


# -------- MOVE TO SHORTLIST --------
@app.route("/shortlist_move/<int:id>")
def shortlist_move(id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE student SET shortlisted = 1 WHERE id = ?", (id,))
    conn.commit()
    conn.close()

    flash("Candidate added to shortlist.", "success")
    return redirect("/dashboard#candidate-" + str(id))


# -------- UNDO SHORTLIST --------
@app.route("/undo_shortlist/<int:id>")
def undo_shortlist(id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE student SET shortlisted = 0 WHERE id = ?", (id,))
    conn.commit()
    conn.close()

    flash("Candidate removed from shortlist.", "info")
    referrer = request.referrer or ""
    if "shortlist" in referrer and "dashboard" not in referrer:
        return redirect("/shortlist")
    return redirect("/dashboard#candidate-" + str(id))


def default_email_subject():
    return f"Shortlisted for {JOB_TITLE} - {COMPANY_NAME}"


def default_email_body(name="{name}"):
    return f"""Dear {name},

We are pleased to inform you that you have been shortlisted for the next stage of the selection process for the position of {JOB_TITLE} at {COMPANY_NAME}.

Your profile has been reviewed, and we found your qualifications and skills to be a strong match for the role. Further details regarding the next steps, including the interview schedule, will be shared with you shortly.

Congratulations on being shortlisted. We wish you success in the upcoming process.

If you have any queries, feel free to contact us.

Best Regards,
Recruitment Team
{COMPANY_NAME}"""


def render_email_body(template, name):
    return template.replace("{name}", name).replace("<Candidate Name>", name)


def send_shortlist_emails(students, subject, body_template):
    """Send customized shortlist emails via Gmail SMTP to the given student rows."""
    if not (SENDER_EMAIL and SENDER_PASSWORD):
        return 0, len(students), (
            f"Email not sent: SENDER_PASSWORD is not set for {SENDER_EMAIL}. "
            "Add your 16-character Gmail App Password to .env or environment variables."
        )

    sent_count = 0
    mail_errors = 0
    auth_failed = False

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(SENDER_EMAIL, SENDER_PASSWORD)
            for student in students:
                name = student["name"] or "Candidate"
                email = (student["email"] or "").strip()
                if not email:
                    mail_errors += 1
                    continue

                msg = MIMEText(render_email_body(body_template, name))
                msg["Subject"] = subject
                msg["From"] = SENDER_EMAIL
                msg["To"] = email

                try:
                    server.send_message(msg)
                    sent_count += 1
                except Exception as e:
                    print(f"Error sending mail to {email}:", e)
                    mail_errors += 1
    except smtplib.SMTPAuthenticationError as e:
        print("Gmail authentication error:", e)
        auth_failed = True
        mail_errors = len(students)
    except Exception as e:
        print("SMTP connection error:", e)
        mail_errors = len(students) - sent_count

    if auth_failed:
        return 0, mail_errors, (
            f"Gmail authentication failed for {SENDER_EMAIL}. "
            "Verify SENDER_PASSWORD in .env is a valid 16-character Gmail App Password."
        )

    return sent_count, mail_errors, None


# -------- SHORTLIST PAGE --------
@app.route("/shortlist")
def shortlist():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT *
        FROM student
        WHERE shortlisted = 1
        ORDER BY id DESC
    """)
    raw_data = cur.fetchall()
    data = []
    for r in raw_data:
        cand_skills = get_student_skills(cur, r["id"])
        data.append(student_row_to_dict(r, cand_skills))
    conn.close()

    return render_template(
        "shortlist.html",
        data=data,
        count=len(data),
        company_name=COMPANY_NAME,
        job_title=JOB_TITLE,
        default_subject=default_email_subject(),
        default_body=default_email_body("{name}"),
        sender_email=SENDER_EMAIL
    )


# -------- SEND MAIL --------
@app.route("/send_mail", methods=["POST"])
def send_mail():
    candidate_id = request.form.get("candidate_id", "").strip()
    subject = request.form.get("subject", "").strip() or default_email_subject()
    body_template = request.form.get("body", "").strip() or default_email_body("{name}")

    conn = get_db()
    cur = conn.cursor()

    if candidate_id:
        cur.execute("SELECT id, name, email FROM student WHERE id = ?", (candidate_id,))
    else:
        cur.execute("SELECT id, name, email FROM student WHERE shortlisted = 1")

    students = cur.fetchall()
    conn.close()

    if not students:
        flash(
            "Candidate not found." if candidate_id else "No candidates are currently shortlisted to send emails to.",
            "warning"
        )
        return redirect("/shortlist")

    sent_count, mail_errors, error_msg = send_shortlist_emails(students, subject, body_template)

    if error_msg:
        flash(error_msg, "danger")
    elif mail_errors == 0:
        if candidate_id:
            target_name = students[0]["name"]
            target_email = students[0]["email"]
            flash(f"Email sent successfully from {SENDER_EMAIL} to {target_name} ({target_email}).", "success")
        else:
            flash(f"Success! Shortlist notification emails sent from {SENDER_EMAIL} to all {sent_count} candidates.", "success")
    else:
        flash(
            f"Sent {sent_count} emails from {SENDER_EMAIL}. {mail_errors} failed (check terminal log).",
            "danger" if sent_count == 0 else "warning"
        )

    if candidate_id:
        return redirect(f"/shortlist#candidate-{candidate_id}")
    return redirect("/shortlist")


# -------- STUDENT REGISTER --------
@app.route("/student", methods=["GET", "POST"])
def student_register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        edu = request.form.get("education", "").strip()
        year = request.form.get("year", "").strip()
        experience = request.form.get("experience", "").strip()

        city = request.form.get("city", "").strip()
        district = request.form.get("district", "").strip()
        state = request.form.get("state", "").strip()
        nationality = request.form.get("nationality", "").strip()

        linkedin = request.form.get("linkedin", "").strip()
        github = request.form.get("github", "").strip()
        portfolio = request.form.get("portfolio", "").strip()

        resume = request.files.get("resume")

        if not (name and email and phone and edu and year and resume and resume.filename):
            flash("Please fill in all required fields and upload a PDF resume.", "danger")
            return redirect("/student")

        if not resume.filename.lower().endswith(".pdf"):
            flash("Invalid file format. Please upload a valid PDF document.", "danger")
            return redirect("/student")

        filename = str(uuid.uuid4()) + "_" + secure_filename(resume.filename)
        path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
        resume.save(path)

        conn = get_db()
        cur = conn.cursor()

        cur.execute("""
            INSERT INTO student(
                name, email, phone, education, year, experience,
                city, district, state, nationality,
                linkedin, github, portfolio, resume
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            name, email, phone, edu, year, experience,
            city, district, state, nationality,
            linkedin, github, portfolio, filename
        ))

        sid = cur.lastrowid
        conn.commit()

        # PDF Skill Extraction
        extracted_skills = set()
        try:
            reader = PdfReader(path)
            text = ""
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    text += " " + page_text.lower()

            words = set(re.sub(r"[^a-z0-9\+\#\s]", " ", text).split())

            SKILL_DICTIONARY = {
                "python", "linux", "frontend", "backend", "ui", "ux",
                "uiux", "cpp", "c++", "c", "devops", "networking",
                "java", "sql", "html", "css", "javascript", "js", "flask",
                "django", "react", "node", "nodejs", "aws", "docker", "git",
                "machine learning", "data science", "ai", "figma"
            }

            # Direct word matching
            for w in words:
                if w in SKILL_DICTIONARY:
                    extracted_skills.add(w)

            # Multi-word or special skills check
            if "machine learning" in text:
                extracted_skills.add("machine learning")
            if "data science" in text:
                extracted_skills.add("data science")
            if "c++" in text or "cpp" in text:
                extracted_skills.add("c++")
            if "ui/ux" in text or "ui ux" in text:
                extracted_skills.add("ui/ux")

            for skill in extracted_skills:
                cur.execute(
                    "INSERT INTO skills VALUES (?, ?)",
                    (sid, skill)
                )

            conn.commit()
        except Exception as e:
            print("Error processing PDF resume:", e)
        finally:
            conn.close()

        skill_count = len(extracted_skills)
        flash(
            f"Registration complete! Your profile has been submitted and your resume was parsed with {skill_count} detected skill{'s' if skill_count != 1 else ''}.",
            "success"
        )
        return redirect("/student")

    return render_template("student_register.html")


# -------- DOWNLOAD / PREVIEW RESUME --------
@app.route("/uploads/<filename>")
def download(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)


# -------- RUN --------
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=10000, debug=True)



