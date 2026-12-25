"""let a question be about one document

Revision ID: add_question_document
Revises: add_questions
Create Date: 2026-12-25

One nullable column. NULL means all of the user's documents, as before. A
question about one document is deleted with it.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "add_question_document"
down_revision: Union[str, None] = "add_questions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("questions", sa.Column("document_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_questions_document", "questions", "documents", ["document_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index("ix_questions_document", "questions", ["document_id"])


def downgrade() -> None:
    op.drop_index("ix_questions_document", table_name="questions")
    op.drop_constraint("fk_questions_document", "questions", type_="foreignkey")
    op.drop_column("questions", "document_id")
