from flask import Flask, render_template, request, redirect, url_for, session
import mysql.connector
import matplotlib.pyplot as plt
import numpy as np
import os

app = Flask(__name__)
app.secret_key = "sec key"

DB = {
    "host": "localhost",
    "user": "root",
    "password": "",
    "database": "dbms_project",
    "autocommit": False,
}

TABLES = {
    "User": "User",
    "User_phone_no": "User_phone_no",
    "Patient": "Patient",
    "Donor": "Donor",
    "Doctor": "Doctor",
    "Doctor_phone_no": "Doctor_phone_no",
    "Organ_available": "Organ_available",
    "Organization": "Organization",
    "Organization_phone_no": "Organization_phone_no",
    "Organization_head": "Organization_head",
    "Transaction": "Transaction",
}

mydb = None
mycursor = None


def reconnect():
    global mydb, mycursor
    try:
        if mydb is None or not mydb.is_connected():
            raise Exception("Reconnect required")
        mydb.ping(reconnect=True, attempts=3, delay=2)
    except Exception:
        mydb = mysql.connector.connect(**DB)
        mycursor = mydb.cursor(buffered=True)


def fetchone_dict(query, params=()):
    reconnect()
    cur = mydb.cursor(dictionary=True)
    cur.execute(query, params)
    row = cur.fetchone()
    cur.close()
    return row


def fetchall_dict(query, params=()):
    reconnect()
    cur = mydb.cursor(dictionary=True)
    cur.execute(query, params)
    rows = cur.fetchall()
    cur.close()
    return rows


def table_exists(table_name):
    reconnect()
    mycursor.execute("SHOW TABLES LIKE %s", (table_name,))
    return mycursor.fetchone() is not None


def column_exists(table_name, column_name):
    reconnect()
    mycursor.execute(
        """
        SELECT COUNT(*)
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s
        """,
        (DB["database"], table_name, column_name),
    )
    row = mycursor.fetchone()
    return bool(row and row[0])


def ensure_support_tables():
    reconnect()
    mycursor.execute(
        "CREATE TABLE IF NOT EXISTS user_account (username VARCHAR(100) PRIMARY KEY, user_id INT NOT NULL)"
    )
    mycursor.execute(
        """
        CREATE TABLE IF NOT EXISTS Messages (
            message_id INT AUTO_INCREMENT PRIMARY KEY,
            username VARCHAR(100) NOT NULL,
            message TEXT NOT NULL
        )
        """
    )
    mycursor.execute("SELECT username FROM login WHERE username=%s", ("admin",))
    if mycursor.fetchone() is None:
        mycursor.execute(
            "INSERT INTO login (username, password) VALUES (%s, %s)",
            ("admin", "admin"),
        )
    mydb.commit()


@app.before_request
def before_request():
    reconnect()
    ensure_support_tables()


def logged_in():
    return bool(session.get("login"))


def admin_guard():
    if not logged_in():
        return redirect(url_for("login"))
    if not session.get("isAdmin"):
        return redirect(url_for("user_home"))
    return None


def user_guard():
    if not logged_in():
        return redirect(url_for("login"))
    if session.get("isAdmin"):
        return redirect(url_for("home"))
    return None


def next_id(table, col):
    reconnect()
    mycursor.execute(f"SELECT MAX({col}) FROM {table}")
    row = mycursor.fetchone()
    return 1 if row[0] is None else int(row[0]) + 1


def cols(table):
    reconnect()
    mycursor.execute(f"SELECT * FROM {table} LIMIT 0")
    return list(mycursor.column_names)


def table_view(table):
    reconnect()
    mycursor.execute(f"SELECT * FROM {table}")
    return render_template(
        "search_and_show_list.html",
        res=mycursor.fetchall(),
        fields=mycursor.column_names,
    )


def add_redirect(id_name, ok):
    return redirect(url_for("add_page", id=id_name, success=str(ok), error=str(not ok)))


def get_user_id_from_username(username):
    reconnect()
    if not username:
        return None

    mycursor.execute(
        "SELECT user_id FROM user_account WHERE TRIM(username)=TRIM(%s)",
        (username,),
    )
    row = mycursor.fetchone()
    if row:
        return row[0]

    # Last-resort fallback only when a single exact name exists in User table.
    mycursor.execute("SELECT User_ID FROM User WHERE TRIM(Name)=TRIM(%s)", (username,))
    row = mycursor.fetchone()
    if row:
        try:
            mycursor.execute(
                "INSERT IGNORE INTO user_account (username, user_id) VALUES (%s, %s)",
                (username, row[0]),
            )
            mydb.commit()
        except Exception:
            mydb.rollback()
        return row[0]
    return None


def render_user_profile_page(error=None):
    user_id = session.get("user_id")
    if not user_id:
        user_id = get_user_id_from_username(session.get("username"))
        session["user_id"] = user_id

    if not user_id:
        return render_template("user_profile.html", user=None, error=error or "Profile not found.")

    user = fetchone_dict(
        """
        SELECT User_ID, Name,
               DATE_FORMAT(Date_of_Birth, '%%Y-%%m-%%d') AS Date_of_Birth,
               Medical_insurance, Medical_history, Street, City, State
        FROM User
        WHERE User_ID = %s
        """,
        (user_id,),
    )

    if not user:
        return render_template("user_profile.html", user=None, error=error or "Profile not found.")

    phones = fetchall_dict("SELECT Phone_no FROM User_phone_no WHERE User_ID=%s", (user_id,))
    if phones:
        user["Phone_no"] = ", ".join([str(x["Phone_no"]) for x in phones if x.get("Phone_no")])

    if column_exists("User", "Blood_Group"):
        bg = fetchone_dict("SELECT Blood_Group FROM User WHERE User_ID=%s", (user_id,))
        if bg:
            user["Blood_Group"] = bg.get("Blood_Group")

    return render_template("user_profile.html", user=user, error=error)


@app.route("/")
@app.route("/home")
def home():
    if not logged_in():
        return render_template("login.html"), 401
    if session.get("isAdmin"):
        return render_template("home.html", username=session.get("username"))
    return redirect(url_for("user_home"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        reconnect()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()

        if not username or not password:
            return render_template("login.html", error="Please enter username and password")

        mycursor.execute(
            "SELECT username, password FROM login WHERE TRIM(username) = TRIM(%s)",
            (username,),
        )
        row = mycursor.fetchone()

        if row is None:
            return render_template("login.html", error="User not found")

        db_password = str(row[1]).strip()
        if password != db_password:
            return render_template("login.html", error="Wrong password")

        session.clear()
        session["login"] = True
        session["username"] = username
        session["isAdmin"] = username.lower() == "admin"
        session["user_id"] = None if session["isAdmin"] else get_user_id_from_username(username)

        return redirect(url_for("home" if session["isAdmin"] else "user_home"))

    return render_template("login.html")


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        reconnect()

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        name = request.form.get("name", "").strip()
        dob = request.form.get("dob", "").strip()
        phone = request.form.get("phone", "").strip()
        city = request.form.get("city", "").strip()
        state = request.form.get("state", "").strip()

        if not all([username, password, name, dob, phone, city, state]):
            return render_template("signup.html", error="Please fill all fields.")

        try:
            mycursor.execute(
                "SELECT username FROM login WHERE TRIM(username)=TRIM(%s)",
                (username,)
            )
            if mycursor.fetchone():
                return render_template("signup.html", error="Username already exists.")

            mycursor.execute("SELECT MAX(User_ID) FROM User")
            row = mycursor.fetchone()
            uid = 1 if row[0] is None else int(row[0]) + 1

            mycursor.execute(
                "INSERT INTO login (username, password) VALUES (%s, %s)",
                (username, password)
            )

            mycursor.execute("""
                INSERT INTO User
                (User_ID, Name, Date_of_Birth, Medical_insurance, Medical_history, Street, City, State)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (uid, name, dob, 0, "None", "-", city, state))

            mycursor.execute(
                "INSERT INTO User_phone_no (User_ID, Phone_no) VALUES (%s, %s)",
                (uid, phone)
            )

            mycursor.execute(
                "INSERT INTO user_account (username, user_id) VALUES (%s, %s)",
                (username, uid)
            )

            mydb.commit()
            return redirect(url_for("login"))

        except Exception as e:
            mydb.rollback()
            print("SIGNUP ERROR =", e)
            return render_template("signup.html", error=f"Signup failed: {e}")

    return render_template("signup.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/user_home")
def user_home():
    g = user_guard()
    if g:
        return g
    return render_template("user_home.html", username=session.get("username"))

@app.route("/user_profile")
def user_profile():
    g = user_guard()
    if g:
        return g

    try:
        reconnect()

        user_id = session.get("user_id")
        username = session.get("username", "").strip()

        if not user_id:
            user_id = get_user_id_from_username(username)
            if user_id:
                session["user_id"] = user_id

        if not user_id:
            return render_template(
                "user_profile.html",
                user=None,
                error="Profile not found. Please sign up again."
            )

        # Build query safely depending on whether Blood_Group column exists
        if column_exists("User", "Blood_Group"):
            mycursor.execute("""
                SELECT
                    User_ID,
                    Name,
                    DATE_FORMAT(Date_of_Birth, '%%Y-%%m-%%d') AS Date_of_Birth,
                    Medical_insurance,
                    Medical_history,
                    Street,
                    City,
                    State,
                    Blood_Group
                FROM User
                WHERE User_ID = %s
            """, (user_id,))
            row = mycursor.fetchone()

            if not row:
                return render_template(
                    "user_profile.html",
                    user=None,
                    error="No user data found."
                )

            user = {
                "User_ID": row[0],
                "Name": row[1],
                "Date_of_Birth": row[2],
                "Medical_insurance": row[3],
                "Medical_history": row[4],
                "Street": row[5],
                "City": row[6],
                "State": row[7],
                "Blood_Group": row[8],
            }
        else:
            mycursor.execute("""
                SELECT
                    User_ID,
                    Name,
                   DATE_FORMAT(Date_of_Birth, '%Y-%m-%d'),
                    Medical_insurance,
                    Medical_history,
                    Street,
                    City,
                    State
                FROM User
                WHERE User_ID = %s
            """, (user_id,))
            row = mycursor.fetchone()

            if not row:
                return render_template(
                    "user_profile.html",
                    user=None,
                    error="No user data found."
                )

            user = {
                "User_ID": row[0],
                "Name": row[1],
                "Date_of_Birth": row[2],
                "Medical_insurance": row[3],
                "Medical_history": row[4],
                "Street": row[5],
                "City": row[6],
                "State": row[7],
                "Blood_Group": "-"
            }

        mycursor.execute(
            "SELECT Phone_no FROM User_phone_no WHERE User_ID=%s",
            (user_id,)
        )
        phone_rows = mycursor.fetchall()

        if phone_rows:
            user["Phone_no"] = ", ".join(str(p[0]) for p in phone_rows if p[0])
        else:
            user["Phone_no"] = "-"

        return render_template("user_profile.html", user=user, error=None)

    except Exception as e:
        print("USER PROFILE ERROR =", e)
        return render_template(
            "user_profile.html",
            user=None,
            error=f"Could not load profile: {e}"
        )
    
@app.route("/donate_organ_page")
def donate_organ_page():
    g = user_guard()
    if g:
        return g
    return render_template("donate_organ.html")


@app.route("/donate_organ", methods=["POST"])
def donate_organ():
    g = user_guard()
    if g:
        return g

    reconnect()

    user_id = session.get("user_id")
    organ = request.form.get("organ", "").strip()
    reason = request.form.get("reason", "").strip()
    organization = request.form.get("organization", "").strip()

    if not user_id:
        return render_template("donate_organ.html", error="User session not found. Please login again.")

    if not organ or not reason or not organization:
        return render_template("donate_organ.html", error="Please fill all fields.")

    try:
        organization_id = int(organization)
    except ValueError:
        return render_template("donate_organ.html", error="Organization ID must be a number.")

    mycursor.execute(
        "SELECT Organization_ID FROM Organization WHERE Organization_ID=%s",
        (organization_id,)
    )
    org_row = mycursor.fetchone()

    if not org_row:
        return render_template("donate_organ.html", error="Invalid Organization ID.")

    try:
        donor_id = next_id("Donor", "Donor_ID")

        mycursor.execute("""
            INSERT INTO Donor
            (Donor_ID, organ_donated, reason_of_donation, Organization_ID, User_ID)
            VALUES (%s, %s, %s, %s, %s)
        """, (donor_id, organ, reason, organization_id, user_id))

        mycursor.execute(
            "INSERT INTO Organ_available (Organ_name, Donor_ID) VALUES (%s, %s)",
            (organ, donor_id)
        )

        mydb.commit()
        return render_template("donate_organ.html", success="Donor form submitted successfully.")

    except Exception as e:
        mydb.rollback()
        print("DONATE ERROR =", e)
        return render_template("donate_organ.html", error=f"Could not submit donor form: {str(e)}")


@app.route("/request_organ_page")
def request_organ_page():
    g = user_guard()
    if g:
        return g

    return render_template(
        "request_organ.html",
        user_id=session.get("user_id")
    )


@app.route("/request_organ", methods=["GET", "POST"])
def request_organ():
    g = user_guard()
    if g:
        return g

    if request.method == "POST":
        try:
            reconnect()

            user_id = session.get("user_id")
            username = session.get("username", "").strip()

            if not user_id:
                user_id = get_user_id_from_username(username)
                if user_id:
                    session["user_id"] = user_id

            if not user_id:
                return render_template(
                    "request_organ.html",
                    error="User profile not found. Please sign up again."
                )

            organ_req = request.form.get("organ_req", "").strip()
            doctor_id = request.form.get("doctor_id", "").strip()
            reason = request.form.get("reason", "").strip()

            if not organ_req or not doctor_id or not reason:
                return render_template(
                    "request_organ.html",
                    error="Please fill all fields."
                )

            try:
                doctor_id = int(doctor_id)
            except ValueError:
                return render_template(
                    "request_organ.html",
                    error="Doctor ID must be a number."
                )

            # Check user exists
            mycursor.execute("SELECT User_ID FROM User WHERE User_ID=%s", (user_id,))
            user_row = mycursor.fetchone()
            if not user_row:
                return render_template(
                    "request_organ.html",
                    error="User record not found in User table."
                )

            # Check doctor exists
            mycursor.execute("SELECT Doctor_ID FROM Doctor WHERE Doctor_ID=%s", (doctor_id,))
            doctor_row = mycursor.fetchone()
            if not doctor_row:
                return render_template(
                    "request_organ.html",
                    error="Invalid Doctor ID."
                )

            patient_id = next_id("Patient", "Patient_ID")

            # IMPORTANT: use reason_of_procurement, not reason
            mycursor.execute("""
                INSERT INTO Patient
                (Patient_ID, organ_req, reason_of_procurement, Doctor_ID, User_ID)
                VALUES (%s, %s, %s, %s, %s)
            """, (patient_id, organ_req, reason, doctor_id, user_id))

            mydb.commit()

            return render_template(
                "request_organ.html",
                success="Organ request submitted successfully."
            )

        except Exception as e:
            mydb.rollback()
            print("REQUEST ORGAN ERROR =", e)
            return render_template(
                "request_organ.html",
                error=f"Could not submit request: {e}"
            )

    return render_template("request_organ.html")
@app.route("/contact_admin_page", methods=["GET", "POST"])
def contact_admin_page():
    g = user_guard()
    if g:
        return g
    return render_template("contact_admin_page.html")


@app.route("/contact_admin", methods=["POST"])
def contact_admin():
    g = user_guard()
    if g:
        return g
    try:
        message = request.form.get("message", "").strip()
        if not message:
            return render_template("contact_admin_page.html", success=False, error=True)
        mycursor.execute(
            "INSERT INTO Messages (username, message) VALUES (%s, %s)",
            (session.get("username"), message),
        )
        mydb.commit()
        return render_template("contact_admin_page.html", success=True, error=False)
    except Exception:
        mydb.rollback()
        return render_template("contact_admin_page.html", success=False, error=True)


@app.route("/search_detail", methods=["GET", "POST"])
def search_detail():
    g = admin_guard()
    if g:
        return g
    return render_template("search_detail.html")


@app.route("/show_update_detail", methods=["POST"])
def show_update_detail():
    g = admin_guard()
    if g:
        return g
    user_id = request.form.get("User_ID", "").strip()
    if not user_id:
        return render_template("search_detail.html")

    mycursor.execute("SELECT * FROM User WHERE User_ID=%s", (user_id,))
    res = mycursor.fetchone()
    fields = mycursor.column_names
    not_found = res is None

    mycursor.execute("SELECT * FROM User_phone_no WHERE User_ID=%s", (user_id,))
    phone_no = mycursor.fetchall()

    mycursor.execute(
        """
        SELECT Patient_ID, organ_req, reason_of_procurement, Doctor_Name
        FROM Patient
        INNER JOIN Doctor ON Doctor.Doctor_ID = Patient.Doctor_ID
        WHERE Patient.User_ID=%s
        """,
        (user_id,),
    )
    res_pat, fields_pat = mycursor.fetchall(), mycursor.column_names

    mycursor.execute(
        """
        SELECT Donor_ID, organ_donated, reason_of_donation, Organization_name
        FROM Donor
        INNER JOIN Organization ON Organization.Organization_ID = Donor.Organization_ID
        WHERE Donor.User_ID=%s
        """,
        (user_id,),
    )
    res_dnr, fields_dnr = mycursor.fetchall(), mycursor.column_names

    mycursor.execute(
        """
        SELECT DISTINCT Transaction.Patient_ID, Transaction.Donor_ID, Organ_ID, Date_of_transaction, Status
        FROM Transaction
        LEFT JOIN Patient ON Patient.Patient_ID = Transaction.Patient_ID
        LEFT JOIN Donor ON Donor.Donor_ID = Transaction.Donor_ID
        WHERE Patient.User_ID=%s OR Donor.User_ID=%s
        """,
        (user_id, user_id),
    )
    res_trans, fields_trans = mycursor.fetchall(), mycursor.column_names

    if "show" in request.form:
        return render_template(
            "show_detail_2.html",
            res=res,
            fields=fields,
            not_found=not_found,
            phone_no=phone_no,
            res_dnr=res_dnr,
            res_pat=res_pat,
            res_trans=res_trans,
            fields_trans=fields_trans,
            fields_dnr=fields_dnr,
            fields_pat=fields_pat,
        )

    if "update" in request.form:
        return render_template("update_detail.html", res=res, fields=fields, not_found=not_found)

    if "delete" in request.form and not not_found:
        mycursor.execute("DELETE FROM User WHERE User_ID=%s", (user_id,))
        mydb.commit()
        return render_template("home.html", username=session.get("username"))

    return redirect(url_for("home"))


@app.route("/test_login_table")
def test_login_table():
    mycursor.execute("SELECT * FROM login")
    rows = mycursor.fetchall()
    return str(rows)


@app.route("/add_<id>_page", methods=["GET", "POST"])
def add_page(id):
    g = admin_guard()
    if g:
        return g
    table = TABLES.get(id)
    if not table:
        return redirect(url_for("home"))
    return render_template(
        "add_page.html",
        fields=cols(table),
        id=id,
        success=request.args.get("success"),
        error=request.args.get("error"),
    )


@app.route("/add_User", methods=["POST"])
def add_User():
    g = admin_guard()
    if g:
        return g
    try:
        if column_exists("User", "Blood_Group"):
            mycursor.execute(
                """
                INSERT INTO User (User_ID, Name, Date_of_Birth, Medical_insurance, Medical_history, Street, City, State, Blood_Group)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    int(request.form["User_ID"]),
                    request.form["Name"],
                    request.form["Date_of_Birth"],
                    int(request.form["Medical_insurance"]) if request.form.get("Medical_insurance") else None,
                    request.form.get("Medical_history") or None,
                    request.form.get("Street") or None,
                    request.form.get("City") or None,
                    request.form.get("State") or None,
                    request.form.get("Blood_Group") or None,
                ),
            )
        else:
            mycursor.execute(
                """
                INSERT INTO User (User_ID, Name, Date_of_Birth, Medical_insurance, Medical_history, Street, City, State)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    int(request.form["User_ID"]),
                    request.form["Name"],
                    request.form["Date_of_Birth"],
                    int(request.form["Medical_insurance"]) if request.form.get("Medical_insurance") else None,
                    request.form.get("Medical_history") or None,
                    request.form.get("Street") or None,
                    request.form.get("City") or None,
                    request.form.get("State") or None,
                ),
            )
        mydb.commit()
        return add_redirect("User", True)
    except Exception:
        mydb.rollback()
        return add_redirect("User", False)


@app.route("/add_User_phone_no", methods=["POST"])
def add_User_phone_no():
    g = admin_guard()
    if g:
        return g
    try:
        mycursor.execute(
            "INSERT INTO User_phone_no (User_ID, Phone_no) VALUES (%s,%s)",
            (int(request.form["User_ID"]), request.form["Phone_no"]),
        )
        mydb.commit()
        return add_redirect("User_phone_no", True)
    except Exception:
        mydb.rollback()
        return add_redirect("User_phone_no", False)


@app.route("/add_Patient", methods=["POST"])
def add_Patient():
    g = admin_guard()
    if g:
        return g
    try:
        mycursor.execute(
            "INSERT INTO Patient (Patient_ID, organ_req, reason_of_procurement, Doctor_ID, User_ID) VALUES (%s,%s,%s,%s,%s)",
            (
                int(request.form["Patient_ID"]),
                request.form["organ_req"],
                request.form.get("reason_of_procurement") or None,
                int(request.form["Doctor_ID"]),
                int(request.form["User_ID"]),
            ),
        )
        mydb.commit()
        return add_redirect("Patient", True)
    except Exception:
        mydb.rollback()
        return add_redirect("Patient", False)


@app.route("/add_Donor", methods=["POST"])
def add_Donor():
    g = admin_guard()
    if g:
        return g
    try:
        donor_id = int(request.form["Donor_ID"])
        organ = request.form["organ_donated"].strip()
        mycursor.execute(
            "INSERT INTO Donor (Donor_ID, organ_donated, reason_of_donation, Organization_ID, User_ID) VALUES (%s,%s,%s,%s,%s)",
            (
                donor_id,
                organ,
                request.form.get("reason_of_donation") or None,
                int(request.form["Organization_ID"]),
                int(request.form["User_ID"]),
            ),
        )
        mycursor.execute(
            "INSERT INTO Organ_available (Organ_name, Donor_ID) VALUES (%s,%s)",
            (organ, donor_id),
        )
        mydb.commit()
        return add_redirect("Donor", True)
    except Exception:
        mydb.rollback()
        return add_redirect("Donor", False)


@app.route("/add_Doctor", methods=["POST"])
def add_Doctor():
    g = admin_guard()
    if g:
        return g
    try:
        org = request.form.get("organization_ID") or request.form.get("Organization_ID")
        mycursor.execute(
            "INSERT INTO Doctor (Doctor_ID, Doctor_Name, Department_Name, organization_ID) VALUES (%s,%s,%s,%s)",
            (
                int(request.form["Doctor_ID"]),
                request.form["Doctor_Name"],
                request.form["Department_Name"],
                int(org),
            ),
        )
        mydb.commit()
        return add_redirect("Doctor", True)
    except Exception:
        mydb.rollback()
        return add_redirect("Doctor", False)


@app.route("/add_Doctor_phone_no", methods=["POST"])
def add_Doctor_phone_no():
    g = admin_guard()
    if g:
        return g
    try:
        mycursor.execute(
            "INSERT INTO Doctor_phone_no (Doctor_ID, Phone_no) VALUES (%s,%s)",
            (int(request.form["Doctor_ID"]), request.form["Phone_no"]),
        )
        mydb.commit()
        return add_redirect("Doctor_phone_no", True)
    except Exception:
        mydb.rollback()
        return add_redirect("Doctor_phone_no", False)


@app.route("/add_Organ_available", methods=["POST"])
def add_Organ_available():
    g = admin_guard()
    if g:
        return g
    try:
        if request.form.get("Organ_ID"):
            mycursor.execute(
                "INSERT INTO Organ_available (Organ_ID, Organ_name, Donor_ID) VALUES (%s,%s,%s)",
                (int(request.form["Organ_ID"]), request.form["Organ_name"], int(request.form["Donor_ID"])),
            )
        else:
            mycursor.execute(
                "INSERT INTO Organ_available (Organ_name, Donor_ID) VALUES (%s,%s)",
                (request.form["Organ_name"], int(request.form["Donor_ID"])),
            )
        mydb.commit()
        return add_redirect("Organ_available", True)
    except Exception:
        mydb.rollback()
        return add_redirect("Organ_available", False)


@app.route("/add_Organization", methods=["POST"])
def add_Organization():
    g = admin_guard()
    if g:
        return g
    try:
        mycursor.execute(
            "INSERT INTO Organization (Organization_ID, Organization_name, Location, Government_approved) VALUES (%s,%s,%s,%s)",
            (
                int(request.form["Organization_ID"]),
                request.form["Organization_name"],
                request.form.get("Location") or None,
                int(request.form["Government_approved"]) if request.form.get("Government_approved") else None,
            ),
        )
        mydb.commit()
        return add_redirect("Organization", True)
    except Exception:
        mydb.rollback()
        return add_redirect("Organization", False)


@app.route("/add_Organization_phone_no", methods=["POST"])
def add_Organization_phone_no():
    g = admin_guard()
    if g:
        return g
    try:
        mycursor.execute(
            "INSERT INTO Organization_phone_no (Organization_ID, Phone_no) VALUES (%s,%s)",
            (int(request.form["Organization_ID"]), request.form["Phone_no"]),
        )
        mydb.commit()
        return add_redirect("Organization_phone_no", True)
    except Exception:
        mydb.rollback()
        return add_redirect("Organization_phone_no", False)


@app.route("/add_Organization_head", methods=["POST"])
def add_Organization_head():
    g = admin_guard()
    if g:
        return g
    try:
        mycursor.execute(
            "INSERT INTO Organization_head (Organization_ID, Employee_ID, Name, Date_of_joining, Term_length) VALUES (%s,%s,%s,%s,%s)",
            (
                int(request.form["Organization_ID"]),
                int(request.form["Employee_ID"]),
                request.form["Name"],
                request.form["Date_of_joining"],
                int(request.form["Term_length"]),
            ),
        )
        mydb.commit()
        return add_redirect("Organization_head", True)
    except Exception:
        mydb.rollback()
        return add_redirect("Organization_head", False)


@app.route("/add_Transaction", methods=["POST"])
def add_Transaction():
    g = admin_guard()
    if g:
        return g
    try:
        organ_id = int(request.form["Organ_ID"])
        mycursor.execute(
            "INSERT INTO Transaction (Patient_ID, Organ_ID, Donor_ID, Date_of_transaction, Status) VALUES (%s,%s,%s,%s,%s)",
            (
                int(request.form["Patient_ID"]),
                organ_id,
                int(request.form["Donor_ID"]),
                request.form["Date_of_transaction"],
                int(request.form["Status"]),
            ),
        )
        mycursor.execute("DELETE FROM Organ_available WHERE Organ_ID=%s", (organ_id,))
        mydb.commit()
        return add_redirect("Transaction", True)
    except Exception:
        mydb.rollback()
        return add_redirect("Transaction", False)


@app.route("/update_user_page", methods=["GET", "POST"])
def update_user_page():
    g = admin_guard()
    if g:
        return g
    c = cols("User")
    return render_template("update_user_page.html", fields=c, res=[None] * len(c))


@app.route("/update_user_details", methods=["POST"])
def update_user_details():
    g = admin_guard()
    if g:
        return g
    try:
        if column_exists("User", "Blood_Group"):
            mycursor.execute(
                """
                UPDATE User
                SET Name=%s, Date_of_Birth=%s, Medical_insurance=%s, Medical_history=%s, Street=%s, City=%s, State=%s, Blood_Group=%s
                WHERE User_ID=%s
                """,
                (
                    request.form.get("Name") or None,
                    request.form.get("Date_of_Birth") or None,
                    int(request.form["Medical_insurance"]) if request.form.get("Medical_insurance") else None,
                    request.form.get("Medical_history") or None,
                    request.form.get("Street") or None,
                    request.form.get("City") or None,
                    request.form.get("State") or None,
                    request.form.get("Blood_Group") or None,
                    int(request.form["User_ID"]),
                ),
            )
        else:
            mycursor.execute(
                "UPDATE User SET Name=%s, Date_of_Birth=%s, Medical_insurance=%s, Medical_history=%s, Street=%s, City=%s, State=%s WHERE User_ID=%s",
                (
                    request.form.get("Name") or None,
                    request.form.get("Date_of_Birth") or None,
                    int(request.form["Medical_insurance"]) if request.form.get("Medical_insurance") else None,
                    request.form.get("Medical_history") or None,
                    request.form.get("Street") or None,
                    request.form.get("City") or None,
                    request.form.get("State") or None,
                    int(request.form["User_ID"]),
                ),
            )
        mydb.commit()
    except Exception:
        mydb.rollback()
    return redirect(url_for("search_detail"))


@app.route("/update_patient_page", methods=["GET", "POST"])
def update_patient_page():
    g = admin_guard()
    if g:
        return g
    c = cols("Patient")
    return render_template("update_patient_page.html", fields=c, res=[None] * len(c))


@app.route("/update_patient_details", methods=["POST"])
def update_patient_details():
    g = admin_guard()
    if g:
        return g
    try:
        mycursor.execute(
            "UPDATE Patient SET reason_of_procurement=%s, Doctor_ID=%s, User_ID=%s WHERE Patient_ID=%s AND organ_req=%s",
            (
                request.form.get("reason_of_procurement") or None,
                int(request.form["Doctor_ID"]),
                int(request.form["User_ID"]),
                int(request.form["Patient_ID"]),
                request.form["organ_req"],
            ),
        )
        mydb.commit()
    except Exception:
        mydb.rollback()
    return redirect(url_for("search_Patient_details"))


@app.route("/update_donor_page", methods=["GET", "POST"])
def update_donor_page():
    g = admin_guard()
    if g:
        return g
    c = cols("Donor")
    return render_template("update_donor_page.html", fields=c, res=[None] * len(c))


@app.route("/update_donor_details", methods=["POST"])
def update_donor_details():
    g = admin_guard()
    if g:
        return g
    try:
        mycursor.execute(
            "UPDATE Donor SET reason_of_donation=%s, Organization_ID=%s, User_ID=%s WHERE Donor_ID=%s AND organ_donated=%s",
            (
                request.form.get("reason_of_donation") or None,
                int(request.form["Organization_ID"]),
                int(request.form["User_ID"]),
                int(request.form["Donor_ID"]),
                request.form["organ_donated"],
            ),
        )
        mydb.commit()
    except Exception:
        mydb.rollback()
    return redirect(url_for("search_Donor_details"))


@app.route("/update_doctor_page", methods=["GET", "POST"])
def update_doctor_page():
    g = admin_guard()
    if g:
        return g
    c = cols("Doctor")
    return render_template("update_doctor_page.html", fields=c, res=[None] * len(c))


@app.route("/update_doctor_details", methods=["POST"])
def update_doctor_details():
    g = admin_guard()
    if g:
        return g
    try:
        org = request.form.get("organization_ID") or request.form.get("Organization_ID")
        mycursor.execute(
            "UPDATE Doctor SET Doctor_Name=%s, Department_Name=%s, organization_ID=%s WHERE Doctor_ID=%s",
            (
                request.form["Doctor_Name"],
                request.form["Department_Name"],
                int(org),
                int(request.form["Doctor_ID"]),
            ),
        )
        mydb.commit()
    except Exception:
        mydb.rollback()
    return redirect(url_for("search_Doctor_details"))


@app.route("/update_organization_page", methods=["GET", "POST"])
def update_organization_page():
    g = admin_guard()
    if g:
        return g
    c = cols("Organization")
    return render_template("update_organization_page.html", fields=c, res=[None] * len(c))


@app.route("/update_organization_details", methods=["POST"])
def update_organization_details():
    g = admin_guard()
    if g:
        return g
    try:
        mycursor.execute(
            "UPDATE Organization SET Organization_name=%s, Location=%s, Government_approved=%s WHERE Organization_ID=%s",
            (
                request.form.get("Organization_name") or None,
                request.form.get("Location") or None,
                int(request.form["Government_approved"]) if request.form.get("Government_approved") else None,
                int(request.form["Organization_ID"]),
            ),
        )
        mydb.commit()
    except Exception:
        mydb.rollback()
    return redirect(url_for("search_Organization_details"))


@app.route("/search_User_details", methods=["GET", "POST"])
def search_User_details():
    g = admin_guard()
    if g:
        return g
    return table_view("User")


@app.route("/search_Patient_details", methods=["GET", "POST"])
def search_Patient_details():
    g = admin_guard()
    if g:
        return g
    return table_view("Patient")


@app.route("/search_Donor_details", methods=["GET", "POST"])
def search_Donor_details():
    g = admin_guard()
    if g:
        return g
    return table_view("Donor")


@app.route("/search_Organ_details", methods=["GET", "POST"])
def search_Organ_details():
    g = admin_guard()
    if g:
        return g
    return table_view("Organ_available")


@app.route("/search_Organization_details", methods=["GET", "POST"])
def search_Organization_details():
    g = admin_guard()
    if g:
        return g
    return table_view("Organization")


@app.route("/search_Organization_head_details", methods=["GET", "POST"])
def search_Organization_head_details():
    g = admin_guard()
    if g:
        return g
    return table_view("Organization_head")


@app.route("/search_Doctor_details", methods=["GET", "POST"])
def search_Doctor_details():
    g = admin_guard()
    if g:
        return g
    return table_view("Doctor")


@app.route("/search_Transaction", methods=["GET", "POST"])
def search_Transaction_details():
    g = admin_guard()
    if g:
        return g
    return table_view("Transaction")


@app.route("/search_log", methods=["GET", "POST"])
def search_log_details():
    g = admin_guard()
    if g:
        return g
    return table_view("log")
@app.route("/become_donor", methods=["GET", "POST"])
def become_donor():
    if not session.get("login"):
        return redirect(url_for("login"))

    if request.method == "POST":
        try:
            reconnect()

            organ_donated = request.form.get("organ_donated", "").strip()
            organization_id = request.form.get("Organization_ID", "").strip()
            reason = request.form.get("reason", "").strip()

            if not organ_donated or not organization_id or not reason:
                return render_template(
                    "become_donor.html",
                    error="Please fill all fields."
                )

            user_id = session.get("user_id")

            if not user_id:
                return render_template(
                    "become_donor.html",
                    error="User session not found. Please login again."
                )

            # check user exists in User table
            mycursor.execute("SELECT User_ID FROM User WHERE User_ID = %s", (user_id,))
            user_row = mycursor.fetchone()

            if not user_row:
                return render_template(
                    "become_donor.html",
                    error="This user does not exist in User table. First create user profile data."
                )

            # optional: check organization exists
            mycursor.execute(
                "SELECT Organization_ID FROM Organization WHERE Organization_ID = %s",
                (int(organization_id),)
            )
            org_row = mycursor.fetchone()

            if not org_row:
                return render_template(
                    "become_donor.html",
                    error="Invalid Organization ID."
                )

            # insert into donor table
            mycursor.execute(
                """
                INSERT INTO Donor (Donor_ID, organ_donated, Organization_ID, reason, User_ID)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (user_id, organ_donated, int(organization_id), reason, user_id)
            )

            mydb.commit()

            return render_template(
                "become_donor.html",
                success="Donor form submitted successfully."
            )

        except Exception as e:
            mydb.rollback()
            print("DONOR FORM ERROR:", e)
            return render_template(
                "become_donor.html",
                error=f"Could not submit donor form: {e}"
            )

    return render_template("become_donor.html")


@app.route("/del_user", methods=["POST"])
def del_user():
    g = admin_guard()
    if g:
        return g
    try:
        user_id = request.form.get("User_ID")

        if not user_id:
            return redirect(url_for("remove_user"))

        mycursor.execute("DELETE FROM User WHERE User_ID=%s", (int(user_id),))
        mydb.commit()

    except Exception as e:
        print("ERROR:", e)
        mydb.rollback()

    return redirect(url_for("remove_user"))


@app.route("/del_patient", methods=["POST"])
def del_patient():
    g = admin_guard()
    if g:
        return g
    try:
        patient_id = request.form.get("Patient_ID")
        organ_req = request.form.get("organ_req")

        if not patient_id or not organ_req:
            return redirect(url_for("remove_patient_page"))

        mycursor.execute(
            "DELETE FROM Patient WHERE Patient_ID=%s AND organ_req=%s",
            (int(patient_id), organ_req),
        )
        mydb.commit()

    except Exception as e:
        print("ERROR:", e)
        mydb.rollback()

    return redirect(url_for("remove_patient_page"))


@app.route("/del_donor", methods=["POST"])
def del_donor():
    g = admin_guard()
    if g:
        return g
    try:
        donor_id = request.form.get("Donor_ID")
        organ = request.form.get("organ_donated")

        if not donor_id or not organ:
            return redirect(url_for("remove_donor_page"))

        mycursor.execute(
            "DELETE FROM Donor WHERE Donor_ID=%s AND organ_donated=%s",
            (int(donor_id), organ),
        )
        mydb.commit()

    except Exception as e:
        print("ERROR:", e)
        mydb.rollback()

    return redirect(url_for("remove_donor_page"))


@app.route("/del_doctor", methods=["POST"])
def del_doctor_route():
    g = admin_guard()
    if g:
        return g
    try:
        doctor_id = request.form.get("Doctor_ID")

        if not doctor_id:
            return redirect(url_for("remove_doctor"))

        mycursor.execute("DELETE FROM Doctor WHERE Doctor_ID=%s", (int(doctor_id),))
        mydb.commit()

    except Exception as e:
        print("ERROR:", e)
        mydb.rollback()

    return redirect(url_for("remove_doctor"))


@app.route("/del_organization", methods=["POST"])
def del_organization():
    g = admin_guard()
    if g:
        return g
    try:
        org_id = request.form.get("Organization_ID")

        if not org_id:
            return redirect(url_for("remove_organization"))

        mycursor.execute(
            "DELETE FROM Organization WHERE Organization_ID=%s",
            (int(org_id),)
        )
        mydb.commit()

    except Exception as e:
        print("ERROR:", e)
        mydb.rollback()

    return redirect(url_for("remove_organization"))


@app.route("/del_organization_head", methods=["POST"])
def del_organization_head():
    g = admin_guard()
    if g:
        return g
    try:
        mycursor.execute(
            "DELETE FROM Organization_head WHERE Organization_ID=%s AND Employee_ID=%s",
            (int(request.form["Organization_ID"]), int(request.form["Employee_ID"])),
        )
        mydb.commit()
    except Exception:
        mydb.rollback()
    return redirect(url_for("home"))


@app.route("/see_messages", methods=["GET", "POST"])
def see_messages():
    g = admin_guard()
    if g:
        return g
    mycursor.execute("SELECT * FROM Messages")
    return render_template("see_messages.html", msg=mycursor.fetchall())


@app.route("/seen_message", methods=["POST"])
def seen_message():
    g = admin_guard()
    if g:
        return g
    mycursor.execute("DELETE FROM Messages WHERE message_id=%s", (request.form.get("id"),))
    mydb.commit()
    return redirect(url_for("see_messages"))


@app.route("/statistics", methods=["GET", "POST"])
def stats():
    g = admin_guard()
    if g:
        return g

    os.makedirs("./static", exist_ok=True)

    mycursor.execute("SELECT organ_donated, COUNT(Donor_ID) FROM Donor GROUP BY organ_donated")
    donor_stats = mycursor.fetchall()
    if donor_stats:
        plt.figure()
        plt.pie([x[1] for x in donor_stats], labels=[x[0] for x in donor_stats])
        plt.savefig("./static/donor_stat.png")
        plt.close()

    mycursor.execute("SELECT organ_req, COUNT(Patient_ID) FROM Patient GROUP BY organ_req")
    patient_stats = mycursor.fetchall()
    if patient_stats:
        plt.figure()
        plt.pie([x[1] for x in patient_stats], labels=[x[0] for x in patient_stats])
        plt.savefig("./static/Patient_stat.jpeg")
        plt.close()

    mycursor.execute(
        "SELECT DISTINCT organ_donated FROM Transaction INNER JOIN Donor ON Transaction.Donor_ID = Donor.Donor_ID"
    )
    organs = [r[0] for r in mycursor.fetchall()]

    success_counts = []
    failure_counts = []

    for organ in organs:
        mycursor.execute(
            "SELECT COUNT(*) FROM Transaction INNER JOIN Donor ON Donor.Donor_ID = Transaction.Donor_ID WHERE organ_donated=%s AND Status=1",
            (organ,),
        )
        success_counts.append(mycursor.fetchone()[0])

        mycursor.execute(
            "SELECT COUNT(*) FROM Transaction INNER JOIN Donor ON Donor.Donor_ID = Transaction.Donor_ID WHERE organ_donated=%s AND Status=0",
            (organ,),
        )
        failure_counts.append(mycursor.fetchone()[0])

    if organs:
        plt.figure()
        ind = np.arange(len(organs))
        width = 0.35
        plt.bar(ind, success_counts, width, label="SUCCESS")
        plt.bar(ind + width, failure_counts, width, label="FAILURE")
        plt.ylabel("Number of transplantation")
        plt.xlabel("Organ")
        plt.title("SUCCESS V/S FAILURE IN ORGAN TRANSPLANTATION")
        plt.xticks(ind + width / 2, organs)
        plt.legend(loc="best")
        plt.savefig("./static/success.jpeg")
        plt.close()

    return render_template("statistics.html")


if __name__ == "__main__":
    reconnect()
    ensure_support_tables()
    app.run(debug=True)
