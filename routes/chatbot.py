from flask import Blueprint, jsonify, render_template, request

from routes.auth import login_required
from utils.ai_engine import generate_chat_reply

chatbot_bp = Blueprint("chatbot", __name__)

MAX_MESSAGE_LENGTH = 4000


@chatbot_bp.route("/chat")
@login_required
def chat():
    return render_template("chatbot.html")


@chatbot_bp.route("/api/chat", methods=["POST"])
@login_required
def chat_api():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON payload."}), 400

    raw_message = data.get("message")
    if not isinstance(raw_message, str):
        return jsonify({"error": "Message is required."}), 400

    message = raw_message.strip()
    if not message:
        return jsonify({"error": "Message is required."}), 400

    if len(message) > MAX_MESSAGE_LENGTH:
        return (
            jsonify({"error": f"Message must be {MAX_MESSAGE_LENGTH} characters or fewer."}),
            400,
        )

    reply, status_code = generate_chat_reply(message)
    if status_code != 200:
        return jsonify({"error": reply}), status_code

    return jsonify({"response": reply}), 200
