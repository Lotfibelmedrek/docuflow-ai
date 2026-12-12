"""add document processing fields

Revision ID: f45e7a982c96
Revises: b7e2a91c4d38
Create Date: 2026-12-13 00:08:50.904893

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f45e7a982c96'
down_revision: Union[str, Sequence[str], None] = 'b7e2a91c4d38'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'documents',
        sa.Column('page_count', sa.Integer(), nullable=True),
    )
    op.add_column(
        'documents',
        sa.Column('word_count', sa.Integer(), nullable=True),
    )
    op.add_column(
        'documents',
        sa.Column('extraction_method', sa.String(length=20), nullable=True),
    )
    op.add_column(
        'documents',
        sa.Column('extracted_text', sa.Text(), nullable=True),
    )
    op.add_column(
        'documents',
        sa.Column('processing_error', sa.Text(), nullable=True),
    )
    op.add_column(
        'documents',
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('documents', 'processed_at')
    op.drop_column('documents', 'processing_error')
    op.drop_column('documents', 'extracted_text')
    op.drop_column('documents', 'extraction_method')
    op.drop_column('documents', 'word_count')
    op.drop_column('documents', 'page_count')
