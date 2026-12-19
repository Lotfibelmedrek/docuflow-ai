"""add document chunks for RAG hybrid retrieval

Revision ID: 8f3a1c7d9b2e
Revises: 61bf3cf41fd5
Create Date: 2026-12-19 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '8f3a1c7d9b2e'
down_revision: Union[str, Sequence[str], None] = '61bf3cf41fd5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the pgvector extension and document_chunks table."""

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        'document_chunks',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('organization_id', sa.UUID(), nullable=False),
        sa.Column('document_id', sa.UUID(), nullable=False),
        sa.Column('chunk_index', sa.Integer(), nullable=False),
        sa.Column('page_number', sa.Integer(), nullable=True),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('normalized_content', sa.Text(), nullable=False),
        sa.Column(
            'content_tsv',
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('simple', normalized_content)",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column('token_count', sa.Integer(), nullable=False),
        sa.Column(
            'embedding',
            Vector(1024),
            nullable=True,
        ),
        sa.Column(
            'embedding_provider',
            sa.String(length=40),
            server_default='hashed',
            nullable=False,
        ),
        sa.Column(
            'embedding_model',
            sa.String(length=160),
            server_default='',
            nullable=False,
        ),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ['document_id'],
            ['documents.id'],
            name=op.f('fk_document_chunks_document_id_documents'),
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['organization_id'],
            ['organizations.id'],
            name=op.f('fk_document_chunks_organization_id_organizations'),
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_document_chunks')),
        sa.UniqueConstraint(
            'document_id',
            'chunk_index',
            name='uq_document_chunks_document_chunk',
        ),
    )
    op.create_index(
        'ix_document_chunks_document_id',
        'document_chunks',
        ['document_id'],
        unique=False,
    )
    op.create_index(
        'ix_document_chunks_organization_id',
        'document_chunks',
        ['organization_id'],
        unique=False,
    )
    op.create_index(
        'ix_document_chunks_content_tsv',
        'document_chunks',
        ['content_tsv'],
        unique=False,
        postgresql_using='gin',
    )
    op.execute(
        "CREATE INDEX ix_document_chunks_embedding_hnsw "
        "ON document_chunks USING hnsw "
        "(embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    """Drop document_chunks (extension stays installed)."""

    op.execute("DROP INDEX IF EXISTS ix_document_chunks_embedding_hnsw")
    op.drop_index(
        'ix_document_chunks_content_tsv',
        table_name='document_chunks',
    )
    op.drop_index(
        'ix_document_chunks_organization_id',
        table_name='document_chunks',
    )
    op.drop_index(
        'ix_document_chunks_document_id',
        table_name='document_chunks',
    )
    op.drop_table('document_chunks')
