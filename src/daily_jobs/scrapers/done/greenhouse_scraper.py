"""
Greenhouse ATS Scraper - API-based
Scrapes job listings from Greenhouse API
"""

import re
import requests
import logging
from typing import List, Dict
from urllib.parse import parse_qs, urlsplit
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)
_BOARD_TOKEN = re.compile(r'^[A-Za-z0-9_-]+$')
_NON_TOKEN_SEGMENTS = {'embed', 'job_board', 'js', 'jobs', 'job'}

def _is_greenhouse_board_host(host: str) -> bool:
    labels = host.split('.')
    return (
        len(labels) >= 3
        and labels[-2:] == ['greenhouse', 'io']
        and labels[0] in {'boards', 'job-boards'}
    )


def greenhouse_known_board_token(url: str) -> str:
    """Return a board token only from a recognized Greenhouse host, embed, or API URL."""
    try:
        parts = urlsplit(str(url or ''))
    except ValueError:
        return ''
    host = (parts.hostname or '').casefold()
    path = [segment for segment in parts.path.split('/') if segment]
    query = parse_qs(parts.query)
    if path[:2] == ['embed', 'job_board']:
        if not (host == 'greenhouse.io' or host.endswith('.greenhouse.io')):
            return ''
        token = (query.get('for') or [''])[0].strip()
        return token if _BOARD_TOKEN.fullmatch(token) else ''
    if host == 'boards-api.greenhouse.io' and len(path) >= 3 and path[:2] == ['v1', 'boards']:
        token = path[2]
        return token if _BOARD_TOKEN.fullmatch(token) else ''
    if _is_greenhouse_board_host(host) and path and path[0].casefold() != 'embed':
        token = path[0]
        return token if _BOARD_TOKEN.fullmatch(token) else ''
    return ''


def greenhouse_board_token(url: str) -> str:
    """Return the Greenhouse board identifier from a board, embed, API, or custom URL."""
    known = greenhouse_known_board_token(url)
    if known:
        return known
    parts = urlsplit(str(url or ''))
    host = (parts.hostname or '').casefold()
    path = [segment for segment in parts.path.split('/') if segment]
    if host.endswith('.greenhouse.io') or host == 'greenhouse.io' or not path:
        return ''
    candidate = path[-1]
    if _BOARD_TOKEN.fullmatch(candidate) and candidate.casefold() not in _NON_TOKEN_SEGMENTS:
        return candidate
    return ''


def canonical_greenhouse_board_url(token: str) -> str:
    return f'https://boards.greenhouse.io/{token}'


def _office_berlin_location(office: dict) -> str:
    office_name = str(office.get('name') or '')
    office_location = office.get('location') or ''
    if isinstance(office_location, dict):
        office_location = office_location.get('name') or office_location.get('location') or ''
    office_location = str(office_location)
    if 'berlin' in office_location.casefold():
        return office_location
    if 'berlin' in office_name.casefold():
        return office_name
    return ''


class GreenhouseScraper:
    def __init__(self, delay: float = 0.2):
        self.delay = delay
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
    
    def scrape_jobs(self, url: str, company_name: str, company_description: str = '', label: str = '', *, strict: bool = False) -> List[Dict]:
        """
        Scrape jobs from Greenhouse API
        
        Args:
            url: Greenhouse career page URL (e.g., https://boards.greenhouse.io/cultureamp)
                 or direct API URL (e.g., https://boards-api.greenhouse.io/v1/boards/company/jobs?content=true)
            company_name: Name of the company
            company_description: Description of the company
            label: Company label/category
            
        Returns:
            List of job dictionaries
        """
        jobs = []
        
        try:
            # Check if URL is already an API URL
            if 'boards-api.greenhouse.io' in url:
                api_url = url
            else:
                company_slug = greenhouse_board_token(url)
                if not company_slug:
                    raise ValueError("Could not resolve Greenhouse board identifier")
                api_url = f"https://boards-api.greenhouse.io/v1/boards/{company_slug}/jobs?content=true"
            
            response = self.session.get(api_url, timeout=15)
            response.raise_for_status()
            
            data = response.json()
            if strict and not isinstance(data.get("jobs"), list):
                raise ValueError("Missing Greenhouse jobs list")
            
            for job_data in data.get('jobs', []):
                try:
                    # Get location name
                    location = job_data.get('location', {})
                    location_name = (
                        str(location.get('name') or '')
                        if isinstance(location, dict)
                        else str(location or '')
                    )
                    
                    # Get departments
                    departments = job_data.get('departments', [])
                    department = departments[0].get('name', '') if departments else ''
                    
                    # Get offices
                    offices = job_data.get('offices') or []
                    office_names = ', '.join(
                        str(office.get('name') or '') for office in offices if isinstance(office, dict)
                    ) if offices else location_name
                    base_location = location_name or office_names
                    location_value = base_location
                    if 'berlin' not in base_location.casefold():
                        berlin_location = ''
                        for office in offices:
                            if isinstance(office, dict):
                                berlin_location = _office_berlin_location(office)
                                if berlin_location:
                                    break
                        if berlin_location:
                            location_value = f'{base_location} / {berlin_location}' if base_location else berlin_location
                    
                    # Clean HTML content
                    content_html = job_data.get('content', '')
                    content_plain = BeautifulSoup(content_html, 'html.parser').get_text(separator=' ', strip=True) if content_html else ''
                    
                    job = {
                        'Company Name': company_name,
                        'Job Title': job_data.get('title', ''),
                        'Location': location_value,
                        'Job Link': job_data.get('absolute_url', ''),
                        'Job Description': content_plain,
                        'Employment Type': '',  # Greenhouse doesn't provide this in API
                        'Department': department,
                        'Posted Date': job_data.get('first_published', '').split('T')[0] if job_data.get('first_published') else '',
                        'Company Description': company_description,
                        'Remote': 'Yes' if 'remote' in location_name.lower() else 'No',
                        'Label': label,
                        'ATS': 'Greenhouse'
                    }
                    jobs.append(job)
                except Exception as e:
                    continue
            
        except Exception:
            if strict:
                raise
        
        return jobs
