import os
import io
import json
import logging
from datetime import datetime
import pandas as pd
import csv

import redis
import pymysql
from flask import Flask, jsonify, request, Response
from dotenv import load_dotenv

load_dotenv() #load from .env

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__) #logs setup and initialization

# ── App ───────────────────────────────────────────────────────────────────────
app = Flask(__name__)

# ── DB Connection ─────────────────────────────────────────────────────────────
def get_db():
    return pymysql.connect(
        host=os.getenv("DB_HOST", "mysql"),
        port=int(os.getenv("DB_PORT", 3306)),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME"),
        cursorclass=pymysql.cursors.DictCursor #return as dictionaries (preferable)
    )

# ── Redis Connection ──────────────────────────────────────────────────────────
def get_redis():
    try:
        r = redis.Redis(
            host=os.getenv("REDIS_HOST", "redis"),
            port=int(os.getenv("REDIS_PORT", 6379)),
            decode_responses=True
        )
        r.ping() #checks connection
        return r
    except Exception as e:
        logger.error(f"Redis unavailable: {e}")
        return None

#katharizw cache dioti meta to update exoun allaksei values pou den exei labei to cache
def invalidate_cache():
    r = get_redis()
    if r:
        for key in r.scan_iter("*"):#wiping the whole cache on writes is much safer
            r.delete(key)
        logger.info("Cache invalidated")

def run_migrations():
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT COUNT(*) as count
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'terminals'
                  AND COLUMN_NAME = 'updated_on'
            """)
            result = cursor.fetchone()
            #metraw an yparxei me to if. an yparxei to count tha dwsei >0
            if result["count"] == 0:
                cursor.execute("""
                    ALTER TABLE terminals
                    ADD COLUMN updated_on DATETIME NULL
                """)
                conn.commit()
                logger.info("Migration: added updated_on column to terminals")
            else:
                logger.info("Migration: updated_on already exists, skipping")
        conn.close()
    except Exception as e:
        logger.error(f"Migration error: {e}")
    
    create_decommission_table() #this runs during migration ensuring its set up

def create_decommission_table():
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS decommission_queue (
                    tid          VARCHAR(20) NOT NULL,
                    queued_on    DATETIME    NOT NULL,
                    delete_after DATETIME    NOT NULL,
                    PRIMARY KEY (tid),
                    FOREIGN KEY (tid) REFERENCES terminals(tid)
                )
            """)
            conn.commit()
            logger.info("decommission_queue table ready")
        conn.close()
    except Exception as e:
        logger.error(f"Error creating decommission_queue: {e}")



# ── Health ────────────────────────────────────────────────────────────────────
@app.route("/health")
def health():
    status = {"database": "ok", "redis": "ok"}
    http_status = 200

    #in addition to the simple health check, db & redis as well

    try:
        conn = get_db()
        conn.close()
    except Exception as e:
        logger.error(f"Health check DB error: {e}")
        status["database"] = "unavailable"
        http_status = 503

    try:
        r = redis.Redis(
            host=os.getenv("REDIS_HOST", "redis"),
            port=int(os.getenv("REDIS_PORT", 6379))
        )
        r.ping()
    except Exception as e:
        logger.error(f"Health check Redis error: {e}")
        status["redis"] = "unavailable"
        http_status = 503

    return jsonify(status), http_status
#runs even if redis or database is down.

# ── A1. List all terminals ────────────────────────────────────────────────────
@app.route("/terminals") #get by default
def get_terminals():
    enabled_filter = request.args.get("enabled")
    cache_key = f"terminals:{enabled_filter}"
    
    r = get_redis() #checks if its on the cache
    if r:
        cached = r.get(cache_key)
        if cached: 
            logger.info(f"Cache HIT for {cache_key}")
            return jsonify(json.loads(cached)), 200
        logger.info(f"Cache MISS for {cache_key}")

    try:
        conn = get_db()
        with conn.cursor() as cursor:
            if enabled_filter is None:
                cursor.execute("""
                    SELECT t.tid, m.mid, t.hardware_model, t.software_version,
                        t.enabled, t.last_call_stamp AS last_call
                    FROM terminals t
                    JOIN merchants m ON t.merchant_id = m.id
                """)
                #!!!!the join is used to utilize the more readable mid. 
                #thisis used in following requests 
            elif enabled_filter.lower() == "true":
                cursor.execute("""
                    SELECT t.tid, m.mid, t.hardware_model, t.software_version,
                        t.enabled, t.last_call_stamp AS last_call
                    FROM terminals t
                    JOIN merchants m ON t.merchant_id = m.id
                    WHERE t.enabled = 1
                """)
            else:
                cursor.execute("""
                    SELECT t.tid, m.mid, t.hardware_model, t.software_version,
                        t.enabled, t.last_call_stamp AS last_call
                    FROM terminals t
                    JOIN merchants m ON t.merchant_id = m.id
                    WHERE t.enabled = 0
                """)
            rows = cursor.fetchall() #gets queries frm execute
        conn.close()
    except Exception as e:
        logger.error(f"DB error in get_terminals: {e}")
        return jsonify({"error": "database error"}), 500

    # Serialize datetime to string
    for row in rows:
        if isinstance(row.get("last_call"), datetime):
            row["last_call"] = row["last_call"].isoformat()
        row["enabled"] = bool(row["enabled"]) #makes values boolean

    if r:
        r.setex(cache_key, 30, json.dumps(rows)) 

    return jsonify(rows), 200




# ── A3. Flagged terminals ─────────────────────────────────────────────────────
@app.route("/terminals/flagged")
def get_flagged_terminals():
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT t.tid, m.mid, t.hardware_model, t.software_version,
                    t.enabled, t.last_call_stamp AS last_call, t.scenario_number
                FROM terminals t
                JOIN merchants m ON t.merchant_id = m.id
                WHERE t.scenario_number IS NOT NULL
                AND t.scenario_number != ''
                AND t.scenario_number != '0'
            """)
            rows = cursor.fetchall()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in get_flagged_terminals: {e}")
        return jsonify({"error": "database error"}), 500

    for row in rows:
        if isinstance(row.get("last_call"), datetime):
            row["last_call"] = row["last_call"].isoformat()
        row["enabled"] = bool(row["enabled"])

    return jsonify(rows), 200

#A2 (kai merika akoma) meta dioti "flagged" tha thewrithei tid value
#to idio gia to decommisioned tou A5

# ── A5. Decommissioned list ───────────────────────────────────────────────────
@app.route("/terminals/decommissioned")
def get_decommissioned():
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT d.tid, d.queued_on, d.delete_after,
                       DATEDIFF(d.delete_after, NOW()) AS days_remaining #ypologizw diafora
                FROM decommission_queue d
            """)
            rows = cursor.fetchall()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in get_decommissioned: {e}")
        return jsonify({"error": "database error"}), 500

    for row in rows:
        if isinstance(row.get("queued_on"), datetime):
            row["queued_on"] = row["queued_on"].isoformat()
        if isinstance(row.get("delete_after"), datetime):
            row["delete_after"] = row["delete_after"].isoformat()

    return jsonify(rows), 200

# ── Bonus. CSV Export ─────────────────────────────────────────────────────────
@app.route("/terminals/export")
def export_terminals_csv():
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT t.tid, m.mid, t.hardware_model, t.hardware_family,
                       t.software_version, t.sdk_version, t.serial_number,
                       t.enabled, t.created_on, t.last_call_stamp AS last_call
                FROM terminals t
                JOIN merchants m ON t.merchant_id = m.id
            """)
            rows = cursor.fetchall()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in export_terminals_csv: {e}")
        return jsonify({"error": "database error"}), 500

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=[
        "tid", "mid", "hardware_model", "hardware_family",
        "software_version", "sdk_version", "serial_number",
        "enabled", "created_on", "last_call"
    ])
    writer.writeheader()

    for row in rows:
        if isinstance(row.get("last_call"), datetime):
            row["last_call"] = row["last_call"].isoformat()
        if isinstance(row.get("created_on"), datetime):
            row["created_on"] = row["created_on"].isoformat()
        row["enabled"] = 1 if row["enabled"] else 0
        writer.writerow(row)

    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=terminals_basic.csv"}
    )

# ── A2. Terminal details ───────────────────────────────────────────────────────
@app.route("/terminals/<tid>")
def get_terminal(tid):
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT t.tid, m.mid, t.hardware_model, t.hardware_family,
                    t.software_version, t.sdk_version, t.scenario_number,
                    t.serial_number, t.enabled, t.created_on,
                    t.last_call_stamp AS last_call
                FROM terminals t
                JOIN merchants m ON t.merchant_id = m.id
                WHERE t.tid = %s #note, used throughout the project, %s gets its value assigned at the
                """, (tid,))
            row = cursor.fetchone()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in get_terminal: {e}")
        return jsonify({"error": "database error"}), 500

    if row is None:
        return jsonify({"error": "terminal not found"}), 404

    if isinstance(row.get("last_call"), datetime):
        row["last_call"] = row["last_call"].isoformat()
    row["enabled"] = bool(row["enabled"])

    return jsonify(row), 200

# ── A4. Flag terminal ─────────────────────────────────────────────────────────
@app.route("/terminals/<tid>/flag", methods=["POST"])
def flag_terminal(tid):
    body = request.get_json()
    if not body or "scenario_number" not in body:
        return jsonify({"error": "scenario_number is required"}), 400

    scenario_number = body["scenario_number"] #prin to parw kanw to parapanw check. Genikh praktikh ston kwdika ayto, prwta check oti ola kala meta assign.
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("SELECT scenario_number FROM terminals WHERE tid = %s", (tid,))
            row = cursor.fetchone()
            if row is None:
                conn.close()
                return jsonify({"error": "terminal not found"}), 404

            old_value = row["scenario_number"]
            cursor.execute("""
                UPDATE terminals
                SET scenario_number = %s, updated_on = NOW() #yparxei sigoura h sthlh
                WHERE tid = %s
            """, (str(scenario_number), tid))
            conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in flag_terminal: {e}")
        return jsonify({"error": "database error"}), 500

    logger.info(f"Flagged {tid}: scenario_number {old_value} -> {scenario_number}")
    invalidate_cache()
    return jsonify({"message": f"Terminal {tid} flagged", "scenario_number": scenario_number}), 200


# ── A4. Unflag terminal ───────────────────────────────────────────────────────
@app.route("/terminals/<tid>/unflag", methods=["POST"])
def unflag_terminal(tid):
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("SELECT scenario_number FROM terminals WHERE tid = %s", (tid,))
            row = cursor.fetchone()
            if row is None:
                conn.close()
                return jsonify({"error": "terminal not found"}), 404

            old_value = row["scenario_number"]
            cursor.execute("""
                UPDATE terminals
                SET scenario_number = '0', updated_on = NOW()
                WHERE tid = %s
            """, (tid,))
            conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in unflag_terminal: {e}")
        return jsonify({"error": "database error"}), 500

    logger.info(f"Unflagged {tid}: scenario_number {old_value} -> 0")
    invalidate_cache()
    return jsonify({"message": f"Terminal {tid} unflagged"}), 200

# ── A5. Decommission terminal ─────────────────────────────────────────────────

@app.route("/terminals/<tid>/decommission", methods=["POST"])
def decommission_terminal(tid):
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("SELECT enabled FROM terminals WHERE tid = %s", (tid,))
            row = cursor.fetchone()
            if row is None:
                conn.close()
                return jsonify({"error": "terminal not found"}), 404
            if row["enabled"] == 0:
                conn.close()
                return jsonify({"error": "terminal already decommissioned"}), 409

            cursor.execute("""
                UPDATE terminals SET enabled = 0 WHERE tid = %s
            """, (tid,))
            cursor.execute("""
                INSERT INTO decommission_queue (tid, queued_on, delete_after)
                VALUES (%s, NOW(), DATE_ADD(NOW(), INTERVAL 3 DAY))
            """, (tid,))
            conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in decommission_terminal: {e}")
        return jsonify({"error": "database error"}), 500

    logger.info(f"Terminal {tid} decommissioned")
    invalidate_cache()
    return jsonify({"message": f"Terminal {tid} decommissioned"}), 200

#───────Feature B─────────

# ── B1. List templates ────────────────────────────────────────────────────────
@app.route("/templates")
def get_templates():
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT id, template_name, hardware_model, hardware_family
                FROM templates
            """)
            rows = cursor.fetchall()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in get_templates: {e}")
        return jsonify({"error": "database error"}), 500

    return jsonify(rows), 200


# ── B2. Template details ──────────────────────────────────────────────────────
@app.route("/templates/<int:template_id>")#instantly check if template id is int or smth else
def get_template(template_id):
    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT id, template_name, hardware_model, hardware_family
                FROM templates
                WHERE id = %s
            """, (template_id,))
            row = cursor.fetchone()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in get_template: {e}")
        return jsonify({"error": "database error"}), 500

    if row is None:
        return jsonify({"error": "template not found"}), 404

    return jsonify(row), 200

# ── B3. Create terminal from template ─────────────────────────────────────────
@app.route("/terminals/from-template", methods=["POST"])
def create_terminal_from_template():
    body = request.get_json()
    if not body or "template_id" not in body or "mid" not in body:
        return jsonify({"error": "template_id and mid are required"}), 400

    template_id = body["template_id"]
    mid = body["mid"]

    try:
        conn = get_db()
        with conn.cursor() as cursor:

            # Check template exists
            cursor.execute("SELECT * FROM templates WHERE id = %s", (template_id,))
            template = cursor.fetchone()
            if template is None:
                conn.close()
                return jsonify({"error": "template not found"}), 404

            # Check merchant exists
            cursor.execute("SELECT id FROM merchants WHERE mid = %s", (mid,))
            merchant = cursor.fetchone()
            if merchant is None:
                conn.close()
                return jsonify({"error": "merchant not found"}), 404

            merchant_id = merchant["id"]

            # Find next TID
            cursor.execute("""
                SELECT tid FROM terminals
                WHERE merchant_id = %s
                ORDER BY tid DESC
                LIMIT 1
            """, (merchant_id,))
            last = cursor.fetchone()

            if last is None:
                # No existing terminals for this merchant, start at 001
                mid_digits = mid.replace("MID", "")[-4:]  # '0101'
                new_tid = f"T{mid_digits}001"  
            else:
                last_tid = last["tid"]      #T0102006
                prefix = last_tid[:5]       # e.g. T0102 #prwta 5
                last_num = int(last_tid[5:]) # e.g. 006 -> 6 #6o kai meta kai ta kanei int
                new_num = str(last_num + 1).zfill(3) #6+1 -> 7 kai .zfill(3) to kanei 3psifio gemizontas mprosta me 0
                new_tid = f"{prefix}{new_num}"
            
            #.zfill fills

            # Insert new terminal
            cursor.execute("""
                INSERT INTO terminals (
                    tid, merchant_id, template_id,
                    hardware_model, hardware_family, enabled, created_on
                ) VALUES (%s, %s, %s, %s, %s, 1, NOW())
            """, (
                new_tid,
                merchant_id,
                template_id,
                template["hardware_model"],
                template["hardware_family"]
            ))
            conn.commit()

        conn.close()
    except Exception as e:
        logger.error(f"DB error in create_terminal_from_template: {e}")
        return jsonify({"error": "database error"}), 500

    logger.info(f"Created terminal {new_tid} from template {template_id} for merchant {mid}")
    invalidate_cache()
    return jsonify({"message": "Terminal created", "tid": new_tid}), 201

#───────Feature C─────────
#implemented

#───────Feature D─────────
# ── D1. Statistics by hardware model ─────────────────────────────────────────
@app.route("/statistics/by-hardware")
def stats_by_hardware():
    cache_key = "statistics:by-hardware"
    r = get_redis()
    if r:
        cached = r.get(cache_key)
        if cached:
            logger.info(f"Cache HIT for {cache_key}")
            return jsonify(json.loads(cached)), 200
        logger.info(f"Cache MISS for {cache_key}")

    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT hardware_model FROM terminals
            """)
            rows = cursor.fetchall()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in stats_by_hardware: {e}")
        return jsonify({"error": "database error"}), 500

    df = pd.DataFrame(rows)
    result = (
        df.groupby("hardware_model")
        .size()
        .reset_index(name="count")
        .to_dict(orient="records")
    )

    response = {
        "generated_at": datetime.now().isoformat(),
        "data": result
    }

    if r:
        r.setex(cache_key, 60, json.dumps(response))

    return jsonify(response), 200

# ── D2. Statistics by state ───────────────────────────────────────────────────
@app.route("/statistics/by-state")
def stats_by_state():
    cache_key = "statistics:by-state"
    r = get_redis()
    if r:
        cached = r.get(cache_key)
        if cached:
            logger.info(f"Cache HIT for {cache_key}")
            return jsonify(json.loads(cached)), 200
        logger.info(f"Cache MISS for {cache_key}")

    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("SELECT enabled FROM terminals")
            rows = cursor.fetchall()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in stats_by_state: {e}")
        return jsonify({"error": "database error"}), 500

    df = pd.DataFrame(rows)
    active = int(df[df["enabled"] == 1].shape[0]) #if enable is true keep that value and with .shape we count
    inactive = int(df[df["enabled"] == 0].shape[0])
    #this is preferable since we are not grouping by column, just a column with various values

    response = {
        "generated_at": datetime.now().isoformat(),
        "active": active,
        "inactive": inactive,
        "total": active + inactive
    }

    if r:
        r.setex(cache_key, 60, json.dumps(response))

    return jsonify(response), 200

# ── D3. Statistics by hardware family ────────────────────────────────────────
@app.route("/statistics/by-hardware-family")
def stats_by_hardware_family():
    cache_key = "statistics:by-hardware-family"
    r = get_redis()
    if r:
        cached = r.get(cache_key)
        if cached:
            logger.info(f"Cache HIT for {cache_key}")
            return jsonify(json.loads(cached)), 200
        logger.info(f"Cache MISS for {cache_key}")

    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("SELECT hardware_family FROM terminals")
            rows = cursor.fetchall()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in stats_by_hardware_family: {e}")
        return jsonify({"error": "database error"}), 500

    df = pd.DataFrame(rows)
    result = (
        df.groupby("hardware_family")
        .size()
        .reset_index(name="count")
        .to_dict(orient="records")
    )

    response = {
        "generated_at": datetime.now().isoformat(),
        "data": result
    }

    if r:
        r.setex(cache_key, 60, json.dumps(response))

    return jsonify(response), 200

# ── D4. Statistics by idle distribution ──────────────────────────────────────
@app.route("/statistics/idle-distribution")
def stats_idle_distribution():
    cache_key = "statistics:idle-distribution"
    r = get_redis()
    if r:
        cached = r.get(cache_key)
        if cached:
            logger.info(f"Cache HIT for {cache_key}")
            return jsonify(json.loads(cached)), 200
        logger.info(f"Cache MISS for {cache_key}")

    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("SELECT last_call_stamp FROM terminals")
            rows = cursor.fetchall()
        conn.close()
    except Exception as e:
        logger.error(f"DB error in stats_idle_distribution: {e}")
        return jsonify({"error": "database error"}), 500

    df = pd.DataFrame(rows)
    df["last_call_stamp"] = pd.to_datetime(df["last_call_stamp"])
    df["days_idle"] = (pd.Timestamp.now() - df["last_call_stamp"]).dt.days

    def bucket(days):
        if days == 0:
            return "Today"
        elif days <= 7:
            return "1-7 days"
        elif days <= 30:
            return "8-30 days"
        elif days <= 90:
            return "31-90 days"
        else:
            return "90+ days"

    df["range"] = df["days_idle"].apply(bucket)

    result = (
        df.groupby("range")
        .size()
        .reset_index(name="count")
        .to_dict(orient="records")
    )

    response = {
        "generated_at": datetime.now().isoformat(),
        "data": result
    }

    if r:
        r.setex(cache_key, 60, json.dumps(response))

    return jsonify(response), 200


# ── Entry Point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    port = int(os.getenv("FLASK_PORT", 8080))
    logger.info(f"Starting TMS API on port {port}")
    run_migrations() #edw bazoume to updated_on/elegxoume an yparxei
    app.run(host="0.0.0.0", port=port, debug=False)