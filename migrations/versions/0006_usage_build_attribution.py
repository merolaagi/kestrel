"""usage events remember the project (build) they served

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('usage_events', schema=None) as batch_op:
        batch_op.add_column(sa.Column('build_id', sa.Integer(), nullable=True))
        batch_op.create_index('ix_usage_events_build_id', ['build_id'], unique=False)
        batch_op.create_foreign_key('fk_usage_events_build_id', 'builds', ['build_id'], ['id'], ondelete='SET NULL')


def downgrade():
    with op.batch_alter_table('usage_events', schema=None) as batch_op:
        batch_op.drop_constraint('fk_usage_events_build_id', type_='foreignkey')
        batch_op.drop_index('ix_usage_events_build_id')
        batch_op.drop_column('build_id')
