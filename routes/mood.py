import logging

from flask import Blueprint, jsonify, render_template, request, session
from sqlalchemy.exc import SQLAlchemyError

from models.db import Mood, db
from routes.auth import login_required

logger = logging.getLogger(__name__)
mood_bp = Blueprint("mood", __name__)

EMOJI_MAP = {1: "😔", 2: "😕", 3: "😐", 4: "🙂", 5: "😄"}


@mood_bp.route("/dashboard")
@login_required
def dashboard():
    user_id = session.get("user_id")
    moods = (
        Mood.query.filter_by(user_id=user_id)
        .order_by(Mood.timestamp.desc())
        .limit(7)
        .all()
    )
    avg_mood = "N/A"
    parsed_moods = [
        {
            "value": m.value,
            "emoji": EMOJI_MAP.get(m.value, ""),
            "time": m.timestamp.strftime("%b %d"),
        }
        for m in moods
    ]

    if moods:
        avg_mood = round(sum(m.value for m in moods) / len(moods), 1)

    return render_template("dashboard.html", avg_mood=avg_mood, recent_moods=parsed_moods)


@mood_bp.route("/api/mood", methods=["POST"])
@login_required
def add_mood():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON payload."}), 400

    raw_value = data.get("value")
    if isinstance(raw_value, bool) or raw_value is None:
        return jsonify({"error": "Invalid mood value."}), 400

    try:
        value = int(raw_value)
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid mood value."}), 400

    if not (1 <= value <= 5):
        return jsonify({"error": "Mood value must be between 1 and 5."}), 400

    try:
        mood = Mood(value=value, user_id=session.get("user_id"))
        db.session.add(mood)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Database error while saving mood entry.")
        return jsonify({"error": "Unable to save mood entry right now."}), 500

    return jsonify({"success": True}), 200


@mood_bp.route("/api/mood/chart", methods=["GET"])
@login_required
def mood_chart_data():
    user_id = session.get("user_id")
    try:
        moods = (
            Mood.query.filter_by(user_id=user_id)
            .order_by(Mood.timestamp.asc())
            .all()
        )
    except SQLAlchemyError:
        logger.exception("Database error while loading mood chart data.")
        return jsonify({"error": "Unable to load mood history right now."}), 500

    labels = [m.timestamp.strftime("%a %I:%M %p") for m in moods]
    values = [m.value for m in moods]
    return jsonify({"labels": labels, "values": values}), 200
