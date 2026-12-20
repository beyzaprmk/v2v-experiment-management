"""Initial schema: scenarios, runs, provenance, artifacts, verification, metrics, assessment.

Revision ID: 0001
Revises: (none)
Create Date: 2026-12-20

Wall-clock timestamp columns are fixed-width ISO 8601 UTC text (String(27)); the application
type is database.models.UTCDateTime. The migration intentionally does not import application
types, so later model changes cannot alter what this revision creates.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0001'
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('requirements',
    sa.Column('requirement_id', sa.String(length=128), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('verification_method', sa.String(length=16), nullable=False),
    sa.Column('acceptance_criterion', sa.Text(), nullable=True),
    sa.Column('source', sa.Text(), nullable=True),
    sa.CheckConstraint("length(requirement_id) BETWEEN 1 AND 128 AND requirement_id NOT GLOB '*[^A-Za-z0-9._-]*' AND requirement_id GLOB '[A-Za-z0-9]*' AND requirement_id NOT LIKE '%..%'", name=op.f('ck_requirements_requirement_id_format')),
    sa.CheckConstraint("verification_method IN ('test', 'analysis', 'inspection', 'demonstration')", name=op.f('ck_requirements_verification_method_valid')),
    sa.PrimaryKeyConstraint('requirement_id', name=op.f('pk_requirements'))
    )
    op.create_table('scenarios',
    sa.Column('scenario_id', sa.String(length=128), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('configuration_version', sa.String(length=64), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('parameters', sa.JSON(), nullable=False),
    sa.Column('source_sha256', sa.String(length=64), nullable=True),
    sa.Column('registered_at', sa.String(length=27), nullable=False),
    sa.Column('updated_at', sa.String(length=27), nullable=False),
    sa.CheckConstraint("length(scenario_id) BETWEEN 1 AND 128 AND scenario_id NOT GLOB '*[^A-Za-z0-9._-]*' AND scenario_id GLOB '[A-Za-z0-9]*' AND scenario_id NOT LIKE '%..%'", name=op.f('ck_scenarios_scenario_id_format')),
    sa.PrimaryKeyConstraint('scenario_id', name=op.f('pk_scenarios'))
    )
    op.create_table('verification_tests',
    sa.Column('test_id', sa.String(length=128), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('scope', sa.String(length=32), nullable=False),
    sa.Column('method', sa.String(length=16), nullable=False),
    sa.Column('procedure', sa.Text(), nullable=False),
    sa.Column('limitations', sa.Text(), nullable=True),
    sa.CheckConstraint("length(test_id) BETWEEN 1 AND 128 AND test_id NOT GLOB '*[^A-Za-z0-9._-]*' AND test_id GLOB '[A-Za-z0-9]*' AND test_id NOT LIKE '%..%'", name=op.f('ck_verification_tests_test_id_format')),
    sa.CheckConstraint("method IN ('test', 'analysis', 'inspection', 'demonstration')", name=op.f('ck_verification_tests_method_valid')),
    sa.CheckConstraint("scope IN ('software_verification', 'model_verification', 'model_validation')", name=op.f('ck_verification_tests_scope_valid')),
    sa.PrimaryKeyConstraint('test_id', name=op.f('pk_verification_tests'))
    )
    op.create_table('requirement_traces',
    sa.Column('requirement_id', sa.String(length=128), nullable=False),
    sa.Column('test_id', sa.String(length=128), nullable=False),
    sa.ForeignKeyConstraint(['requirement_id'], ['requirements.requirement_id'], name=op.f('fk_requirement_traces_requirement_id_requirements'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['test_id'], ['verification_tests.test_id'], name=op.f('fk_requirement_traces_test_id_verification_tests'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('requirement_id', 'test_id', name=op.f('pk_requirement_traces'))
    )
    op.create_table('runs',
    sa.Column('run_id', sa.String(length=128), nullable=False),
    sa.Column('scenario_id', sa.String(length=128), nullable=False),
    sa.Column('seed', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('backend', sa.String(length=16), nullable=False),
    sa.Column('run_directory', sa.Text(), nullable=False),
    sa.Column('created_at', sa.String(length=27), nullable=False),
    sa.Column('started_at', sa.String(length=27), nullable=True),
    sa.Column('ended_at', sa.String(length=27), nullable=True),
    sa.Column('duration_s', sa.Float(), nullable=True),
    sa.Column('return_code', sa.Integer(), nullable=True),
    sa.Column('timed_out', sa.Boolean(), nullable=True),
    sa.Column('failure_reason', sa.Text(), nullable=True),
    sa.Column('manifest_sha256', sa.String(length=64), nullable=True),
    sa.CheckConstraint("backend IN ('local', 'docker')", name=op.f('ck_runs_backend_valid')),
    sa.CheckConstraint("length(run_id) BETWEEN 1 AND 128 AND run_id NOT GLOB '*[^A-Za-z0-9._-]*' AND run_id GLOB '[A-Za-z0-9]*' AND run_id NOT LIKE '%..%'", name=op.f('ck_runs_run_id_format')),
    sa.CheckConstraint("status IN ('created', 'running', 'completed', 'failed', 'timed_out', 'interrupted')", name=op.f('ck_runs_status_valid')),
    sa.CheckConstraint('duration_s IS NULL OR duration_s >= 0', name=op.f('ck_runs_duration_non_negative')),
    sa.CheckConstraint('manifest_sha256 IS NULL OR length(manifest_sha256) = 64', name=op.f('ck_runs_manifest_sha256_format')),
    sa.CheckConstraint('seed >= 0', name=op.f('ck_runs_seed_non_negative')),
    sa.ForeignKeyConstraint(['scenario_id'], ['scenarios.scenario_id'], name=op.f('fk_runs_scenario_id_scenarios'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('run_id', name=op.f('pk_runs'))
    )
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_runs_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_runs_scenario_id'), ['scenario_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_runs_status'), ['status'], unique=False)

    op.create_table('artifacts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.String(length=128), nullable=False),
    sa.Column('relative_path', sa.Text(), nullable=False),
    sa.Column('artifact_type', sa.String(length=32), nullable=False),
    sa.Column('role', sa.String(length=16), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('modified_at', sa.String(length=27), nullable=False),
    sa.Column('indexed_at', sa.String(length=27), nullable=False),
    sa.CheckConstraint("artifact_type IN ('stdout', 'stderr', 'event_log', 'manager_event_log', 'analysis', 'other')", name=op.f('ck_artifacts_artifact_type_valid')),
    sa.CheckConstraint("length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'", name=op.f('ck_artifacts_sha256_format')),
    sa.CheckConstraint("role IN ('raw', 'derived')", name=op.f('ck_artifacts_role_valid')),
    sa.CheckConstraint('size_bytes >= 0', name=op.f('ck_artifacts_size_non_negative')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.run_id'], name=op.f('fk_artifacts_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_artifacts')),
    sa.UniqueConstraint('run_id', 'relative_path', name=op.f('uq_artifacts_run_id_relative_path'))
    )
    op.create_table('assessment_records',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('topic', sa.String(length=48), nullable=False),
    sa.Column('statement', sa.Text(), nullable=False),
    sa.Column('rationale', sa.Text(), nullable=True),
    sa.Column('subject_run_id', sa.String(length=128), nullable=True),
    sa.Column('subject_scenario_id', sa.String(length=128), nullable=True),
    sa.Column('evidence', sa.JSON(), nullable=False),
    sa.Column('assessor', sa.Text(), nullable=False),
    sa.Column('assessed_at', sa.String(length=27), nullable=False),
    sa.Column('review_status', sa.String(length=16), nullable=False),
    sa.CheckConstraint("review_status IN ('draft', 'reviewed')", name=op.f('ck_assessment_records_review_status_valid')),
    sa.CheckConstraint("topic IN ('intended_use', 'assumptions', 'limitations', 'data_pedigree', 'input_pedigree', 'verification', 'validation', 'uncertainty', 'sensitivity', 'robustness', 'technical_review', 'process_and_product_management', 'results_assessment', 'traceability')", name=op.f('ck_assessment_records_topic_valid')),
    sa.ForeignKeyConstraint(['subject_run_id'], ['runs.run_id'], name=op.f('fk_assessment_records_subject_run_id_runs'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['subject_scenario_id'], ['scenarios.scenario_id'], name=op.f('fk_assessment_records_subject_scenario_id_scenarios'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_assessment_records'))
    )
    with op.batch_alter_table('assessment_records', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_assessment_records_topic'), ['topic'], unique=False)

    op.create_table('environment_snapshots',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.String(length=128), nullable=False),
    sa.Column('platform', sa.JSON(), nullable=False),
    sa.Column('tool_versions', sa.JSON(), nullable=False),
    sa.Column('manager_git', sa.JSON(), nullable=False),
    sa.Column('simulation_git', sa.JSON(), nullable=False),
    sa.Column('manager_commit', sa.String(length=64), nullable=True),
    sa.Column('simulation_commit', sa.String(length=64), nullable=True),
    sa.Column('simulation_dirty', sa.Boolean(), nullable=True),
    sa.Column('captured_at', sa.String(length=27), nullable=False),
    sa.ForeignKeyConstraint(['run_id'], ['runs.run_id'], name=op.f('fk_environment_snapshots_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_environment_snapshots')),
    sa.UniqueConstraint('run_id', name=op.f('uq_environment_snapshots_run_id'))
    )
    with op.batch_alter_table('environment_snapshots', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_environment_snapshots_simulation_commit'), ['simulation_commit'], unique=False)

    op.create_table('issues',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.String(length=128), nullable=True),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('severity', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('created_at', sa.String(length=27), nullable=False),
    sa.Column('resolved_at', sa.String(length=27), nullable=True),
    sa.CheckConstraint("(status = 'open') = (resolved_at IS NULL)", name=op.f('ck_issues_resolved_at_matches_status')),
    sa.CheckConstraint("severity IN ('low', 'medium', 'high', 'critical')", name=op.f('ck_issues_severity_valid')),
    sa.CheckConstraint("status IN ('open', 'resolved', 'rejected')", name=op.f('ck_issues_status_valid')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.run_id'], name=op.f('fk_issues_run_id_runs'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_issues'))
    )
    op.create_table('metric_results',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.String(length=128), nullable=False),
    sa.Column('metric_id', sa.String(length=128), nullable=False),
    sa.Column('definition_version', sa.String(length=32), nullable=False),
    sa.Column('value', sa.Float(), nullable=True),
    sa.Column('unit', sa.String(length=32), nullable=False),
    sa.Column('valid', sa.Boolean(), nullable=False),
    sa.Column('n_samples', sa.Integer(), nullable=False),
    sa.Column('n_missing', sa.Integer(), nullable=False),
    sa.Column('computed_at', sa.String(length=27), nullable=False),
    sa.Column('details', sa.JSON(), nullable=False),
    sa.CheckConstraint('n_samples >= 0 AND n_missing >= 0', name=op.f('ck_metric_results_counts_non_negative')),
    sa.CheckConstraint('valid = 0 OR value IS NOT NULL', name=op.f('ck_metric_results_valid_requires_value')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.run_id'], name=op.f('fk_metric_results_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_metric_results'))
    )
    with op.batch_alter_table('metric_results', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_metric_results_run_id_metric_id'), ['run_id', 'metric_id'], unique=False)

    op.create_table('run_configurations',
    sa.Column('run_id', sa.String(length=128), nullable=False),
    sa.Column('scenario_definition', sa.JSON(), nullable=False),
    sa.Column('parameters', sa.JSON(), nullable=False),
    sa.Column('argv', sa.JSON(), nullable=False),
    sa.Column('working_directory', sa.Text(), nullable=False),
    sa.Column('environment', sa.JSON(), nullable=False),
    sa.Column('timeout_s', sa.Float(), nullable=False),
    sa.Column('config_effective_sha256', sa.String(length=64), nullable=False),
    sa.CheckConstraint("length(config_effective_sha256) = 64 AND config_effective_sha256 NOT GLOB '*[^0-9a-f]*'", name=op.f('ck_run_configurations_config_effective_sha256_format')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.run_id'], name=op.f('fk_run_configurations_run_id_runs'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('run_id', name=op.f('pk_run_configurations'))
    )
    op.create_table('uncertainty_records',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.String(length=128), nullable=True),
    sa.Column('scenario_id', sa.String(length=128), nullable=True),
    sa.Column('source', sa.Text(), nullable=False),
    sa.Column('uncertainty_type', sa.String(length=16), nullable=False),
    sa.Column('characterization_method', sa.Text(), nullable=False),
    sa.Column('assumptions', sa.Text(), nullable=True),
    sa.Column('impact', sa.Text(), nullable=True),
    sa.Column('recorded_at', sa.String(length=27), nullable=False),
    sa.CheckConstraint("uncertainty_type IN ('aleatory', 'epistemic')", name=op.f('ck_uncertainty_records_uncertainty_type_valid')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.run_id'], name=op.f('fk_uncertainty_records_run_id_runs'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['scenario_id'], ['scenarios.scenario_id'], name=op.f('fk_uncertainty_records_scenario_id_scenarios'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_uncertainty_records'))
    )
    op.create_table('verification_results',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('test_id', sa.String(length=128), nullable=False),
    sa.Column('run_id', sa.String(length=128), nullable=True),
    sa.Column('outcome', sa.String(length=16), nullable=False),
    sa.Column('evaluated_at', sa.String(length=27), nullable=False),
    sa.Column('evidence', sa.JSON(), nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('limitations', sa.Text(), nullable=True),
    sa.CheckConstraint("outcome IN ('pass', 'fail', 'inconclusive', 'not_executed', 'not_applicable')", name=op.f('ck_verification_results_outcome_valid')),
    sa.ForeignKeyConstraint(['run_id'], ['runs.run_id'], name=op.f('fk_verification_results_run_id_runs'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['test_id'], ['verification_tests.test_id'], name=op.f('fk_verification_results_test_id_verification_tests'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_verification_results'))
    )
    with op.batch_alter_table('verification_results', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_verification_results_test_id_evaluated_at'), ['test_id', 'evaluated_at'], unique=False)



def downgrade() -> None:
    # Downgrading the initial revision would drop every experiment record. Restore a backup
    # (v2v-em db restore) instead.
    raise RuntimeError("refusing to downgrade the initial schema: it would delete all experiment records")
