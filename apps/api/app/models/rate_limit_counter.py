
from datetime import datetime, timezone

from sqlalchemy import DateTime, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RateLimitCounter(Base):
    """A fixed-window request counter used to throttle abuse-prone endpoints.

    The counter lives in PostgreSQL so the limit is shared by every API
    process and survives restarts. A row is created on the first request
    of a window and incremented atomically afterwards, which keeps the
    check correct under concurrent requests.
    """

    __tablename__ = "rate_limit_counters"

    __table_args__ = (
        Index(
            "ix_rate_limit_counters_window_start",
            "window_start",
        ),
    )

    bucket: Mapped[str] = mapped_column(
        String(64),
        primary_key=True,
    )

    counter_key: Mapped[str] = mapped_column(
        "key",
        String(255),
        primary_key=True,
    )

    window_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
