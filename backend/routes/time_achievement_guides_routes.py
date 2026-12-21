"""Time achievement guide APIs."""
from flask import Blueprint, jsonify

from backend.services.time_achievement_guides import all_guides, recommended_for_user

time_achievement_guides_bp = Blueprint("time_achievement_guides", __name__)


@time_achievement_guides_bp.route("/api/time-achievement-guides/all", methods=["GET"])
def time_achievement_guides_all():
    return jsonify({"success": True, "guides": all_guides()}), 200


@time_achievement_guides_bp.route("/api/time-achievement-guides/user/<user_id>/recommended", methods=["GET"])
def time_achievement_guides_recommended(user_id):
    return jsonify({
        "success": True,
        "user_id": user_id,
        "recommended": recommended_for_user(user_id),
    }), 200
