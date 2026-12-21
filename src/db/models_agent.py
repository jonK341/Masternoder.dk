"""Agent table used by debugger test-data routes."""
from src.db.models import db


class Agent(db.Model):
    """Personal agent rows created by the test-data debugger."""
    __tablename__ = "agents"
    __table_args__ = {"extend_existing": True}

    id = db.Column(db.String(36), primary_key=True)
    user_id = db.Column(db.String(100), nullable=False, index=True)
    agent_name = db.Column(db.String(200), nullable=False, index=True)
    agent_type = db.Column(db.String(50), default="assistant")
    level_system_1 = db.Column(db.Integer, default=1)
    level_system_2 = db.Column(db.Integer, default=1)
    level_system_3 = db.Column(db.Integer, default=1)
    total_tasks_completed = db.Column(db.Integer, default=0)
    total_skills_learned = db.Column(db.Integer, default=0)
    total_missions_accomplished = db.Column(db.Integer, default=0)
    total_points_earned = db.Column(db.Integer, default=0)
    behavior_pattern = db.Column(db.Text, default="{}")
    learning_rate = db.Column(db.Float, default=0.1)
    personality_traits = db.Column(db.Text, default="{}")
    current_location = db.Column(db.String(200), nullable=True)
    location_history = db.Column(db.Text, default="[]")
    navigation_enabled = db.Column(db.Boolean, default=True)
    calendar_level = db.Column(db.Integer, default=1)
    calendar_data = db.Column(db.Text, default="{}")
    top100_tasks = db.Column(db.Text, default="[]")
    top50_skills = db.Column(db.Text, default="[]")
    top25_missions = db.Column(db.Text, default="[]")
    top10_achievements = db.Column(db.Text, default="[]")
    unified_points = db.Column(db.Text, default="{}")
    effects = db.Column(db.Text, default="{}")
    active_effects = db.Column(db.Text, default="[]")
    video_generation_count = db.Column(db.Integer, default=0)
    video_generation_opinions = db.Column(db.Text, default="[]")
    service_worker_coordination = db.Column(db.Text, default="{}")
    agent_metadata = db.Column("metadata", db.Text, default="{}")
    created_at = db.Column(db.DateTime, server_default=db.func.now())
    updated_at = db.Column(db.DateTime, server_default=db.func.now(), onupdate=db.func.now())

    def __init__(self, metadata=None, **kwargs):
        if metadata is not None and "agent_metadata" not in kwargs:
            kwargs["agent_metadata"] = metadata
        super().__init__(**kwargs)
