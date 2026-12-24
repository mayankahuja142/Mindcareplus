import logging

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from sqlalchemy.exc import SQLAlchemyError

from models.db import Journal, db
from routes.auth import login_required

logger = logging.getLogger(__name__)
journal_bp = Blueprint("journal", __name__)

MAX_TITLE_LENGTH = 255
MAX_CONTENT_LENGTH = 10000


@journal_bp.route("/journal", methods=["GET", "POST"])
@login_required
def journal_page():
    user_id = session.get("user_id")
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        content = (request.form.get("content") or "").strip()

        if not title or not content:
            flash("Title and content are required.")
            return redirect(url_for("journal.journal_page"))

        if len(title) > MAX_TITLE_LENGTH:
            flash(f"Title must be {MAX_TITLE_LENGTH} characters or fewer.")
            return redirect(url_for("journal.journal_page"))

        if len(content) > MAX_CONTENT_LENGTH:
            flash(f"Journal entry must be {MAX_CONTENT_LENGTH} characters or fewer.")
            return redirect(url_for("journal.journal_page"))

        try:
            new_entry = Journal(title=title, content=content, user_id=user_id)
            db.session.add(new_entry)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Database error while saving journal entry.")
            flash("Unable to save journal entry right now. Please try again.")

        return redirect(url_for("journal.journal_page"))

    entries = (
        Journal.query.filter_by(user_id=user_id)
        .order_by(Journal.timestamp.desc())
        .all()
    )
    return render_template("journal.html", entries=entries)
