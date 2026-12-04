"""seo and funnel

Revision ID: aff149458664
Revises: 4d00dec92d22
Create Date: 2026-12-04

Adds only the SEO and funnel tables. (The initial migration does not cover
every table in models.py; those pre-existing gaps are left alone here.)
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision = 'aff149458664'
down_revision = '4d00dec92d22'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('page_exit_daily',
    sa.Column('id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('project_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('date', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('page_path', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('page_title', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('sessions', sa.Integer(), nullable=False),
    sa.Column('exits', sa.Integer(), nullable=False),
    sa.Column('exit_rate', sa.Float(), nullable=True),
    sa.Column('bounce_rate', sa.Float(), nullable=True),
    sa.Column('avg_time_on_page_seconds', sa.Float(), nullable=True),
    sa.ForeignKeyConstraint(['project_id'], ['project.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id', 'date', 'page_path', name='uq_page_exit_day')
    )
    with op.batch_alter_table('page_exit_daily', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_page_exit_daily_date'), ['date'], unique=False)
        batch_op.create_index(batch_op.f('ix_page_exit_daily_page_path'), ['page_path'], unique=False)
        batch_op.create_index(batch_op.f('ix_page_exit_daily_project_id'), ['project_id'], unique=False)

    op.create_table('seo_connection',
    sa.Column('id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('project_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('source', sqlmodel.sql.sqltypes.AutoString(length=40), nullable=False),
    sa.Column('site_url', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('property_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('status', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('last_sync_at', sqlmodel.sql.sqltypes.UTCDateTime(), nullable=True),
    sa.Column('last_error', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('created_at', sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
    sa.Column('updated_at', sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['project.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id', 'source', name='uq_seo_conn_source')
    )
    with op.batch_alter_table('seo_connection', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_seo_connection_project_id'), ['project_id'], unique=False)

    op.create_table('seo_metric_daily',
    sa.Column('id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('project_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('date', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('source', sqlmodel.sql.sqltypes.AutoString(length=40), nullable=False),
    sa.Column('clicks', sa.Integer(), nullable=True),
    sa.Column('impressions', sa.Integer(), nullable=True),
    sa.Column('ctr', sa.Float(), nullable=True),
    sa.Column('avg_position', sa.Float(), nullable=True),
    sa.Column('sessions', sa.Integer(), nullable=True),
    sa.Column('users', sa.Integer(), nullable=True),
    sa.Column('indexed_pages', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['project_id'], ['project.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id', 'date', 'source', name='uq_seo_metric_day')
    )
    with op.batch_alter_table('seo_metric_daily', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_seo_metric_daily_date'), ['date'], unique=False)
        batch_op.create_index(batch_op.f('ix_seo_metric_daily_project_id'), ['project_id'], unique=False)

    op.create_table('funnel_definition',
    sa.Column('id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('project_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('environment_id', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    sa.Column('name', sqlmodel.sql.sqltypes.AutoString(length=200), nullable=False),
    sa.Column('steps', sa.JSON(), nullable=False),
    sa.Column('is_default', sa.Boolean(), nullable=False),
    sa.Column('created_at', sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
    sa.Column('updated_at', sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['environment_id'], ['environment.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['project.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('funnel_definition', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_funnel_definition_project_id'), ['project_id'], unique=False)

    op.create_table('seo_snapshot',
    sa.Column('id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('project_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('environment_id', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    sa.Column('source', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('captured_at', sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
    sa.Column('pages_checked', sa.Integer(), nullable=False),
    sa.Column('pages_with_issues', sa.Integer(), nullable=False),
    sa.Column('avg_mobile_score', sa.Float(), nullable=True),
    sa.Column('avg_desktop_score', sa.Float(), nullable=True),
    sa.Column('notes', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.ForeignKeyConstraint(['environment_id'], ['environment.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['project.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('seo_snapshot', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_seo_snapshot_project_id'), ['project_id'], unique=False)

    op.create_table('funnel_step_daily',
    sa.Column('id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('project_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('funnel_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('date', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('step_no', sa.Integer(), nullable=False),
    sa.Column('step_label', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('page_path', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('users', sa.Integer(), nullable=False),
    sa.Column('sessions', sa.Integer(), nullable=False),
    sa.Column('conversion_from_previous', sa.Float(), nullable=True),
    sa.Column('drop_off_count', sa.Integer(), nullable=False),
    sa.Column('drop_off_rate', sa.Float(), nullable=True),
    sa.ForeignKeyConstraint(['funnel_id'], ['funnel_definition.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['project.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('funnel_id', 'date', 'step_no', name='uq_funnel_step_day')
    )
    with op.batch_alter_table('funnel_step_daily', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_funnel_step_daily_date'), ['date'], unique=False)
        batch_op.create_index(batch_op.f('ix_funnel_step_daily_funnel_id'), ['funnel_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_funnel_step_daily_project_id'), ['project_id'], unique=False)

    op.create_table('seo_page_check',
    sa.Column('id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('snapshot_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('project_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('url', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('status_code', sa.Integer(), nullable=True),
    sa.Column('title', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('title_length', sa.Integer(), nullable=False),
    sa.Column('meta_description', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('meta_length', sa.Integer(), nullable=False),
    sa.Column('canonical', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('has_og', sa.Boolean(), nullable=False),
    sa.Column('h1_count', sa.Integer(), nullable=False),
    sa.Column('h1_text', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('images_total', sa.Integer(), nullable=False),
    sa.Column('images_missing_alt', sa.Integer(), nullable=False),
    sa.Column('load_ms', sa.Integer(), nullable=False),
    sa.Column('mobile_score', sa.Float(), nullable=True),
    sa.Column('desktop_score', sa.Float(), nullable=True),
    sa.Column('lcp_ms', sa.Float(), nullable=True),
    sa.Column('cls_score', sa.Float(), nullable=True),
    sa.Column('inp_ms', sa.Float(), nullable=True),
    sa.Column('issues', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['project.id'], ),
    sa.ForeignKeyConstraint(['snapshot_id'], ['seo_snapshot.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('seo_page_check', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_seo_page_check_project_id'), ['project_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_seo_page_check_snapshot_id'), ['snapshot_id'], unique=False)


def downgrade() -> None:
    op.drop_table('seo_page_check')
    op.drop_table('funnel_step_daily')
    op.drop_table('seo_snapshot')
    op.drop_table('funnel_definition')
    op.drop_table('seo_metric_daily')
    op.drop_table('seo_connection')
    op.drop_table('page_exit_daily')
