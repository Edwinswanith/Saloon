"""Remove legacy indexes and fields outside application startup.

Run manually during a maintenance window:
    python backend/migrations/cleanup_legacy_indexes_and_fields.py

The operations are idempotent. This script is intentionally not imported by
the Flask application, so serverless cold starts never mutate the database.
"""

import sys
from pathlib import Path

from pymongo import MongoClient


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from utils.env_config import (  # noqa: E402
    get_app_runtime,
    get_mongodb_db,
    get_mongodb_uri,
)


def cleanup_legacy_indexes_and_fields(db):
    changes = []

    index_cleanup = (
        ('customers', ('mobile_1', 'referral_code_1')),
        ('appointments', ('idx_appointments_staff_date_status_perf',)),
        ('staffs', ('mobile_1',)),
    )
    for collection_name, index_names in index_cleanup:
        collection = db[collection_name]
        existing = collection.index_information()
        for index_name in index_names:
            if index_name in existing:
                collection.drop_index(index_name)
                changes.append(f'dropped {collection_name}.{index_name}')

    if 'staff_temp_assignments' in db.list_collection_names():
        db['staff_temp_assignments'].drop()
        changes.append('dropped staff_temp_assignments collection')

    result = db['staff_leaves'].update_many(
        {'covered_by': {'$exists': True}},
        {'$unset': {'covered_by': ''}},
    )
    if result.modified_count:
        changes.append(
            f'removed staff_leaves.covered_by from {result.modified_count} records'
        )

    return changes


def main():
    get_app_runtime()  # Fail closed before opening a connection.
    client = MongoClient(get_mongodb_uri())
    try:
        db = client[get_mongodb_db()]
        changes = cleanup_legacy_indexes_and_fields(db)
        if changes:
            for change in changes:
                print(f'[MIGRATION] {change}')
        else:
            print('[MIGRATION] No legacy database changes were required.')
    finally:
        client.close()


if __name__ == '__main__':
    main()
