"""Interactive adapter for the non-interactive DOS extraction service."""
from postprocess.extractors.dos import (TASKS, FOLDER_NAMES, ORBITALS, result_folder_name,
    reserve_result_folder, validate_atoms, build_input, collect_requests, extract)


def export_results(project_id, api):
    requests = collect_requests(api.ask)
    if not requests:
        return True
    return extract(project_id, api._latest_run_id(project_id),
                   [(task, selections) for task, selections, _ in requests], api)
