"""Fill missing publication DOIs in the local report through the existing queue."""

import time

import httpx

from .doi import DoiRegistryError, lookup_doi
from .models import NirDoiMatch
from .nir import report_data


DOI_JOB = "nir_doi"


def process_doi_job(job):
    year = job.parameters["year"]
    data = report_data(job.owner, year, job.parameters["author"])
    rows = {row["doi_key"]: row for row in data["rows"] if row["doi_key"] and not row["doi_searched"]}
    job.total = len(rows)
    job.stage = "Поиск в Crossref и DataCite"
    job.save(update_fields=["total", "stage"])
    found = 0
    warnings = []
    with httpx.Client(
        timeout=8, follow_redirects=False, headers={"User-Agent": "ISMME-NIR-DOI/1.0", "Accept": "application/json"},
    ) as client:
        for key, row in rows.items():
            if job.processed:
                # Crossref's public search allows one query per second.
                time.sleep(1)
            try:
                names = [name for _, name in row["people"]]
                doi, source = lookup_doi(client, row["title"], year, names, row["category"])
            except DoiRegistryError as exc:
                warnings.append(f"{exc} Поиск остановлен. Уже найденные DOI сохранены.")
                break
            NirDoiMatch.objects.update_or_create(
                owner=job.owner, work_key=key, defaults={"doi": doi, "source": source},
            )
            found += bool(doi)
            job.processed += 1
            job.save(update_fields=["processed"])

    job.state = "partial" if warnings else "completed"
    job.stage = f"Найдено DOI — {found}. Без совпадения — {job.processed - found}."
    job.warnings = warnings
    job.save(update_fields=["state", "stage", "warnings"])
