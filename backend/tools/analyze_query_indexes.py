"""Read-only execution-statistics audit for the isolated demo database.

Run only after configuring the demo environment locally:
    APP_RUNTIME=demo python backend/tools/analyze_query_indexes.py

The auditor never prints filters, identifiers, connection details, or records.
It does not create, alter, or remove indexes.
"""

import json
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv
from pymongo import ASCENDING, DESCENDING, MongoClient


BACKEND_DIR = Path(__file__).resolve().parents[1]
LOCAL_AUDIT_ENV = BACKEND_DIR / '.env.phase4.local'
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from utils.env_config import (  # noqa: E402
    RuntimeConfigurationError,
    get_app_runtime,
    get_mongodb_db,
    get_mongodb_uri,
)


@dataclass(frozen=True)
class QuerySpec:
    name: str
    collection: str
    filter_kind: str
    sort: tuple = ()
    limit: int = 100
    requires_campaign: bool = False


QUERY_SPECS = (
    QuerySpec(
        'appointment_calendar', 'appointments', 'branch_date',
        (('appointment_date', ASCENDING), ('start_time', ASCENDING)), 500,
    ),
    QuerySpec(
        'bill_history', 'bills', 'active_branch_date',
        (('bill_date', DESCENDING),), 100,
    ),
    QuerySpec('dashboard_bills', 'bills', 'active_branch_date', (), 0),
    QuerySpec(
        'customer_list', 'customers', 'active_customers',
        (('created_at', DESCENDING),),
        100,
    ),
    QuerySpec(
        'campaign_eligible_customers', 'customers', 'consented_customers',
        (('first_name', ASCENDING), ('last_name', ASCENDING), ('_id', ASCENDING)),
        100,
    ),
    QuerySpec(
        'notification_poll', 'notifications', 'open_owner_notifications',
        (('created_at', DESCENDING),), 50,
    ),
    QuerySpec(
        'campaign_queue', 'campaign_whatsapp_recipients', 'queued_recipients',
        (('created_at', ASCENDING),), 20, True,
    ),
    QuerySpec(
        'campaign_progress', 'campaign_whatsapp_recipients', 'campaign_recipients',
        (), 0, True,
    ),
    QuerySpec(
        'campaign_claim', 'offer_campaigns', 'claimable_campaigns',
        (('created_at', ASCENDING),), 1,
    ),
    QuerySpec(
        'expense_period', 'expenses', 'expense_branch_date',
        (('expense_date', DESCENDING),), 100,
    ),
)


def _query_filter(kind, branch_id, campaign_id=None):
    end = datetime.utcnow()
    start = end - timedelta(days=30)
    if kind == 'branch_date':
        return {'branch': branch_id, 'appointment_date': {'$gte': start, '$lte': end}}
    if kind == 'expense_branch_date':
        return {'branch': branch_id, 'expense_date': {'$gte': start, '$lte': end}}
    if kind == 'active_branch_date':
        return {
            'branch': branch_id,
            'is_deleted': False,
            'bill_date': {'$gte': start, '$lte': end},
        }
    if kind == 'active_customers':
        return {'branch': branch_id, 'merged_into': None}
    if kind == 'consented_customers':
        return {
            'branch': branch_id,
            'merged_into': None,
            'whatsapp_consent': True,
        }
    if kind == 'open_owner_notifications':
        return {
            'branch': branch_id,
            'for_roles': 'owner',
            'is_resolved': False,
        }
    if kind == 'queued_recipients':
        return {'campaign': campaign_id, 'status': 'queued'}
    if kind == 'campaign_recipients':
        return {'campaign': campaign_id}
    if kind == 'claimable_campaigns':
        return {
            'queued_count': {'$gt': 0},
            'status': {'$in': ['queued', 'processing', 'in_progress']},
        }
    raise ValueError(f'Unsupported query filter kind: {kind}')


def _winning_plan_stages(plan):
    """Collect safe stage and index names from a MongoDB winning plan."""
    stages = []
    indexes = []

    def visit(value):
        if isinstance(value, dict):
            stage = value.get('stage')
            index_name = value.get('indexName')
            if isinstance(stage, str):
                stages.append(stage)
            if isinstance(index_name, str):
                indexes.append(index_name)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(plan or {})
    return sorted(set(stages)), sorted(set(indexes))


def summarize_explain(name, collection, explain):
    planner = explain.get('queryPlanner') or {}
    execution = explain.get('executionStats') or {}
    stages, indexes = _winning_plan_stages(planner.get('winningPlan'))
    returned = int(execution.get('nReturned') or 0)
    docs_examined = int(execution.get('totalDocsExamined') or 0)
    keys_examined = int(execution.get('totalKeysExamined') or 0)
    denominator = max(returned, 1)
    return {
        'query': name,
        'collection': collection,
        'stages': stages,
        'indexes': indexes,
        'n_returned': returned,
        'docs_examined': docs_examined,
        'keys_examined': keys_examined,
        'docs_per_result': round(docs_examined / denominator, 2),
        'execution_time_ms': int(execution.get('executionTimeMillis') or 0),
        'collection_scan': 'COLLSCAN' in stages,
    }


def _explain_find(db, spec, query_filter):
    command = {
        'find': spec.collection,
        'filter': query_filter,
    }
    if spec.sort:
        command['sort'] = dict(spec.sort)
    if spec.limit:
        command['limit'] = spec.limit
    return db.command('explain', command, verbosity='executionStats')


def audit_demo_database(db):
    branch = db['branches'].find_one({}, {'_id': 1})
    if not branch:
        raise RuntimeConfigurationError(
            'Saloon_demo needs at least one branch before index analysis.'
        )
    campaign = db['offer_campaigns'].find_one({}, {'_id': 1})

    results = []
    for spec in QUERY_SPECS:
        if spec.requires_campaign and not campaign:
            results.append({
                'query': spec.name,
                'collection': spec.collection,
                'skipped': True,
                'reason': 'no_demo_campaign',
            })
            continue
        query_filter = _query_filter(
            spec.filter_kind,
            branch['_id'],
            campaign['_id'] if campaign else None,
        )
        explain = _explain_find(db, spec, query_filter)
        results.append(summarize_explain(spec.name, spec.collection, explain))
    return results


def main():
    # Optional local credentials stay in a git-ignored file and are loaded
    # without replacing values already supplied by the calling environment.
    if LOCAL_AUDIT_ENV.is_file():
        load_dotenv(LOCAL_AUDIT_ENV, override=False)

    if get_app_runtime() != 'demo':
        raise RuntimeConfigurationError(
            'Index analysis is permitted only with APP_RUNTIME=demo.'
        )
    database_name = get_mongodb_db()
    if database_name != 'Saloon_demo':
        raise RuntimeConfigurationError(
            'Index analysis is permitted only against Saloon_demo.'
        )

    client = MongoClient(
        get_mongodb_uri(),
        serverSelectionTimeoutMS=10000,
        connectTimeoutMS=10000,
        socketTimeoutMS=20000,
    )
    try:
        client.admin.command('ping')
        report = {
            'runtime': 'demo',
            'database': 'Saloon_demo',
            'read_only': True,
            'generated_at_utc': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
            'queries': audit_demo_database(client[database_name]),
        }
        print(json.dumps(report, indent=2, sort_keys=True))
    finally:
        client.close()


if __name__ == '__main__':
    main()
