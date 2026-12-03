import os
import random

from flask import Flask, jsonify, render_template, request, session

from database import (
    add_review, create_user, get_db, get_media_review_stats, get_reviews_for_media,
    get_user_by_email, init_db, store_otp, update_user_password, verify_otp,
    verify_user_credentials,
)
from services.browse import browse, options, parse_filters, parse_sort, sort_items
from services.movie_api import (
    get_category_items, get_media_detail, get_multi_platform_reviews,
    search_live_media, seed_cache_if_empty,
)

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY') or os.urandom(24)

with app.app_context():
    init_db()
    seed_cache_if_empty()

def blend(api_rating, stats):
    api = api_rating or 7.5
    if stats['count'] and stats['avg_rating']:
        return round(api * 0.7 + stats['avg_rating'] * 2.0 * 0.3, 1)
    return api

def enrich(item):
    stats = get_media_review_stats(item['id'])
    return {**item, 'review_stats': stats, 'blended_rating': blend(item.get('api_rating'), stats)}

def body():
    return request.get_json(silent=True) or {}

def field(data, key):
    return (data.get(key) or '').strip()

def send_otp(email, purpose):
    code = f"{random.randint(100000, 999999)}"
    store_otp(email, code, purpose)
    return code

def err(message, status=400):
    return jsonify({"error": message}), status

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/media/discover')
def discover_media():
    category = request.args.get('category', '').strip()
    results = [enrich(i) for i in get_category_items(category)]
    return jsonify({"category": category, "count": len(results), "results": results})

@app.route('/api/media/search')
def search_media():
    q = request.args.get('q', '').strip()
    if not q:
        return discover_media()
    like = f"%{q.lower()}%"
    cols = ('title', 'genre', 'actors', 'director', 'category', 'language', 'plot')
    conn = get_db()
    local = [dict(r) for r in conn.execute(
        "SELECT * FROM media_cache WHERE " + " OR ".join(f"LOWER({c}) LIKE ?" for c in cols) +
        " OR year LIKE ? ORDER BY api_rating DESC", [like] * 8).fetchall()]
    conn.close()
    live = search_live_media(q) if len(local) < 4 else []
    seen, merged = set(), []
    for item in local + live:
        if item['id'] not in seen:
            seen.add(item['id'])
            merged.append(enrich(item))
    return jsonify({"query": q, "count": len(merged), "results": merged})

@app.route('/api/media/options')
def media_options():
    return jsonify(options())

@app.route('/api/media/browse')
def browse_media():
    filters, keys = parse_filters(request.args), parse_sort(request.args.get('sort'))
    try:
        chunk = int(request.args.get('page', 1))
    except ValueError:
        chunk = 1
    items, has_more = browse(filters, keys, chunk)
    results = sort_items([enrich(i) for i in items], keys)
    return jsonify({"page": chunk, "count": len(results), "has_more": has_more, "results": results})

@app.route('/api/media/detail/<media_id>')
def media_detail(media_id):
    item = get_media_detail(media_id)
    if not item:
        return err("Media not found", 404)
    out = enrich(item)
    out['reviews'] = get_reviews_for_media(media_id)
    out['platform_reviews'] = get_multi_platform_reviews(
        media_id=media_id, title=item.get('title', ''), media_type=item.get('type', 'movie'),
        category=item.get('category', ''), item_data=item)
    return jsonify(out)

@app.route('/api/reviews', methods=['POST'])
def submit_review():
    data = body()
    media_id, review_text = data.get('media_id'), field(data, 'review_text')
    if not media_id or not data.get('rating') or not review_text:
        return err("Media ID, rating, and review text are required")
    try:
        rating = float(data['rating'])
    except (TypeError, ValueError):
        return err("Invalid rating")
    if not 1 <= rating <= 5:
        return err("Rating must be between 1 and 5 stars")

    user = session.get('user')
    name = field(data, 'user_name') or (user['name'] if user else "Anonymous Critic")
    email = user['email'] if user else data.get('user_email', '')
    review_id = add_review(media_id, user['id'] if user else None, name, email,
                           rating, field(data, 'headline'), review_text)
    return jsonify({"success": True, "review_id": review_id,
                    "review_stats": get_media_review_stats(media_id),
                    "message": "Review submitted successfully!"})

@app.route('/api/media/compare', methods=['POST'])
def compare_media():
    ids = body().get('ids')
    if not ids or not isinstance(ids, list):
        return err("Please provide an array of media IDs")

    items = []
    for media_id in ids[:6]:
        item = get_media_detail(media_id)
        if not item:
            continue
        stats = get_media_review_stats(media_id)
        api = float(item.get('api_rating') or 7.0)
        community = round(stats['avg_rating'] * 2.0, 1) if stats['avg_rating'] else api
        items.append({
            "id": item["id"], "title": item["title"], "year": item.get("year", "N/A"),
            "type": item.get("type", "movie"), "genre": item.get("genre", "N/A"),
            "language": item.get("language", "N/A"),
            "api_rating": api, "community_rating": community,
            "blended_rating": blend(api, stats), "review_count": stats["count"],
        })
    return jsonify({"count": len(items), "items": items})

@app.route('/api/auth/register', methods=['POST'])
def register():
    data = body()
    name, email, password = field(data, 'name'), field(data, 'email').lower(), field(data, 'password')
    if not (name and email and password):
        return err("All fields are required")
    if get_user_by_email(email):
        return err("An account with this email already exists", 409)
    code = send_otp(email, "register")
    session['pending_register'] = {"name": name, "email": email, "password": password}
    return jsonify({"status": "otp_required", "email": email,
                    "message": f"Verification code sent to {email}",
                    "simulated_code": code})

@app.route('/api/auth/login-step1', methods=['POST'])
def login_step1():
    data = body()
    email, password = field(data, 'email').lower(), field(data, 'password')
    if not (email and password):
        return err("Email and password are required")
    if not verify_user_credentials(email, password):
        return err("Invalid email or password", 401)
    code = send_otp(email, "login")
    session['pending_login_email'] = email
    return jsonify({"status": "otp_required", "email": email,
                    "message": f"Two-step verification code sent to {email}",
                    "simulated_code": code})

@app.route('/api/auth/verify-otp', methods=['POST'])
def verify_otp_endpoint():
    data = body()
    email, code, purpose = field(data, 'email').lower(), field(data, 'code'), data.get('purpose', 'login')
    if not (email and code):
        return err("Email and OTP code are required")
    if not verify_otp(email, code, purpose):
        return err("Invalid or expired verification code")

    if purpose == 'register':
        pending = session.get('pending_register')
        if not pending or pending['email'] != email:
            return err("Registration session expired. Please register again.")
        user = create_user(pending['name'], pending['email'], pending['password'])
        session.pop('pending_register', None)
        session['user'] = user
        return jsonify({"status": "authenticated", "user": user,
                        "message": "Account created and verified successfully!"})

    if purpose == 'login':
        found = get_user_by_email(email)
        if not found:
            return err("User not found", 404)
        user = {"id": found['id'], "name": found['name'], "email": found['email']}
        session['user'] = user
        session.pop('pending_login_email', None)
        return jsonify({"status": "authenticated", "user": user,
                        "message": "Two-step verification successful! Welcome back."})

    if purpose == 'reset':
        return jsonify({"status": "otp_verified",
                        "message": "Code verified. You may now set a new password."})
    return err("Unknown purpose")

@app.route('/api/auth/forgot-password', methods=['POST'])
def forgot_password():
    email = field(body(), 'email').lower()
    if not email:
        return err("Email is required")
    if not get_user_by_email(email):
        return err("No account found with that email address", 404)
    code = send_otp(email, "reset")
    return jsonify({"status": "otp_sent", "email": email,
                    "message": f"Password reset OTP sent to {email}", "simulated_code": code})

@app.route('/api/auth/reset-password', methods=['POST'])
def reset_password():
    data = body()
    email, code, new_password = field(data, 'email').lower(), field(data, 'code'), field(data, 'new_password')
    if not (email and code and new_password):
        return err("All fields are required")
    if not verify_otp(email, code, "reset"):
        return err("Invalid or expired OTP code")
    update_user_password(email, new_password)
    return jsonify({"success": True, "message": "Password has been successfully reset! You can now log in."})

@app.route('/api/auth/me')
def get_current_user():
    return jsonify({"user": session.get('user')})

@app.route('/api/auth/logout', methods=['POST'])
def logout():
    session.pop('user', None)
    return jsonify({"success": True, "message": "Logged out successfully."})

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5001))
    debug = os.environ.get('FLASK_DEBUG', 'false').lower() == 'true'
    print(f"Vastav Movie Arena running on http://127.0.0.1:{port}/")
    app.run(host='0.0.0.0', port=port, debug=debug)
