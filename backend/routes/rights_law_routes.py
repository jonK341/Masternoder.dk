"""Rights and law page APIs."""
from flask import Blueprint, jsonify, request

from backend.services.rights_law_system import (
    create_group,
    get_paragraph,
    group_discussions,
    join_group,
    list_groups,
    list_paragraphs,
    read_paragraph,
    user_groups,
    user_participation,
    user_rights,
)

rights_law_bp = Blueprint("rights_law", __name__)


def _uid(fallback: str = "default_user") -> str:
    body = request.get_json(silent=True) or {}
    return (
        (body.get("user_id") or request.args.get("user_id") or fallback) or fallback
    ).strip() or fallback


@rights_law_bp.route("/api/rights-law/paragraphs", methods=["GET"])
def rights_law_paragraphs():
    return jsonify({"success": True, "paragraphs": list_paragraphs()}), 200


@rights_law_bp.route("/api/rights-law/paragraphs/<paragraph_id>", methods=["GET"])
def rights_law_paragraph(paragraph_id):
    paragraph = get_paragraph(paragraph_id)
    if not paragraph:
        return jsonify({"success": False, "error": "Paragraph not found"}), 404
    return jsonify({"success": True, "paragraph": paragraph}), 200


@rights_law_bp.route("/api/rights-law/paragraphs/<paragraph_id>/read", methods=["POST"])
def rights_law_read(paragraph_id):
    result = read_paragraph(_uid(), paragraph_id)
    return jsonify(result), (200 if result.get("success") else 404)


@rights_law_bp.route("/api/rights-law/groups", methods=["GET"])
def rights_law_groups():
    return jsonify({"success": True, "groups": list_groups()}), 200


@rights_law_bp.route("/api/rights-law/groups/create", methods=["POST"])
def rights_law_create_group():
    body = request.get_json(silent=True) or {}
    result = create_group(
        _uid(),
        body.get("group_name") or "",
        body.get("description") or "",
        body.get("category") or "general",
        bool(body.get("is_public", True)),
    )
    return jsonify(result), (200 if result.get("success") else 400)


@rights_law_bp.route("/api/rights-law/groups/<group_id>/join", methods=["POST"])
def rights_law_join(group_id):
    result = join_group(_uid(), group_id)
    return jsonify(result), (200 if result.get("success") else 404)


@rights_law_bp.route("/api/rights-law/groups/<group_id>/discussions", methods=["GET"])
def rights_law_discussions(group_id):
    result = group_discussions(group_id)
    return jsonify(result), (200 if result.get("success") else 404)


@rights_law_bp.route("/api/rights-law/user/<user_id>/groups", methods=["GET"])
def rights_law_user_groups(user_id):
    return jsonify({"success": True, "groups": user_groups(user_id)}), 200


@rights_law_bp.route("/api/rights-law/user/<user_id>/rights", methods=["GET"])
def rights_law_user_rights(user_id):
    return jsonify(user_rights(user_id)), 200


@rights_law_bp.route("/api/rights-law/user/<user_id>/participation", methods=["GET"])
def rights_law_user_participation(user_id):
    return jsonify(user_participation(user_id)), 200
