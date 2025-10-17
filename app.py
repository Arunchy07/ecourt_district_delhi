from flask import Flask, render_template, request, jsonify
import requests
from bs4 import BeautifulSoup
import json
import os
from datetime import datetime
import base64
import re
import time

app = Flask(__name__)

class CourtScraper:
    def __init__(self):
        self.base_url = "https://newdelhi.dcourts.gov.in"
        self.session = requests.Session()
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
            'Accept-Encoding': 'gzip, deflate, br',
            'DNT': '1',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1',
            'X-Requested-With': 'XMLHttpRequest',
        }

    def get_initial_data(self):
        """Get initial form data including court complexes"""
        try:
            url = f"{self.base_url}/cause-list-%e2%81%84-daily-board/"
            response = self.session.get(url, headers=self.headers)
            soup = BeautifulSoup(response.content, 'html.parser')
            
            # Extract court complexes
            court_complexes = []
            complex_select = soup.find('select', {'id': 'est_code'})
            if complex_select:
                for option in complex_select.find_all('option'):
                    if option.get('value') and option.get('value') != '':
                        court_complexes.append({
                            'value': option['value'],
                            'text': option.get_text(strip=True)
                        })

            # Extract hidden form fields
            hidden_fields = {}
            hidden_inputs = soup.find_all('input', {'type': 'hidden'})
            for inp in hidden_inputs:
                if inp.get('name') and inp.get('value'):
                    hidden_fields[inp['name']] = inp['value']
            
            # Get initial captcha
            captcha_data = self.get_captcha_data(soup)
            
            return {
                'court_complexes': court_complexes,
                'hidden_fields': hidden_fields,
                'captcha_data': captcha_data,
                'success': True
            }
            
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def get_court_lists(self, court_complex, cause_type=2, hidden_fields=None, captcha_data=None):
        """Get court numbers via AJAX call like the real website"""
        try:
            url = f"{self.base_url}/wp-admin/admin-ajax.php"
            
            # Prepare payload exactly like the real website
            payload = {
                'action': 'get_court_lists',
                'service_type': 'courtComplex',
                'est_code': court_complex,
                'cause_type': str(cause_type),
                'es_ajax_request': '1'
            }
            
            # Add hidden fields
            if hidden_fields:
                payload.update(hidden_fields)
            
            # Add captcha data
            if captcha_data:
                if 'captcha_id' in captcha_data:
                    payload['scid'] = captcha_data['captcha_id']
                if 'token_name' in captcha_data and 'token_value' in captcha_data:
                    payload[captcha_data['token_name']] = captcha_data['token_value']
            
            print(f"Sending court list request with payload: {payload}")
            
            # Set specific headers for AJAX request
            ajax_headers = self.headers.copy()
            ajax_headers.update({
                'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                'Referer': f'{self.base_url}/cause-list-%e2%81%84-daily-board/',
                'Accept': 'application/json, text/javascript, */*; q=0.01',
                'X-Requested-With': 'XMLHttpRequest'
            })
            
            response = self.session.post(url, data=payload, headers=ajax_headers)
            print(f"Court list response status: {response.status_code}")
            
            if response.status_code == 200:
                try:
                    data = response.json()
                    print(f"Parsed JSON response keys: {data.keys()}")
                    
                    if data.get('success'):
                        # FIXED: Handle different response structures
                        courts_html = self.extract_courts_html_from_response(data)
                        courts = self.parse_court_options(courts_html)
                        
                        return {
                            'success': True,
                            'courts': courts,
                            'raw_response': data,
                            'debug_info': {
                                'response_type': 'json',
                                'courts_found': len(courts),
                                'has_data_field': 'data' in data
                            }
                        }
                    else:
                        return {'success': False, 'error': data.get('message', 'Unknown error')}
                except json.JSONDecodeError as e:
                    print(f"JSON decode error: {e}")
                    # Try to parse as HTML directly
                    courts = self.parse_court_html(response.text)
                    return {
                        'success': True,
                        'courts': courts,
                        'raw_response': {'data': response.text},
                        'debug_info': {
                            'response_type': 'html_direct',
                            'courts_found': len(courts)
                        }
                    }
            else:
                return {'success': False, 'error': f'HTTP {response.status_code}'}
                
        except Exception as e:
            print(f"Error in get_court_lists: {str(e)}")
            return {'success': False, 'error': str(e)}

    def extract_courts_html_from_response(self, data):
        """Extract courts HTML from different possible response structures"""
        # Try multiple possible locations for the courts HTML
        courts_html = ""
        
        # Case 1: Direct HTML in 'data' field
        if 'data' in data and data['data']:
            courts_html = data['data']
            print("Found courts HTML in 'data' field")
        
        # Case 2: HTML in nested structure
        elif 'raw_response' in data and 'data' in data['raw_response']:
            courts_html = data['raw_response']['data']
            print("Found courts HTML in 'raw_response.data' field")
        
        # Case 3: Direct courts array (unlikely but handle it)
        elif 'courts' in data and isinstance(data['courts'], str):
            courts_html = data['courts']
            print("Found courts HTML in 'courts' field")
        
        # Case 4: If data is a string containing HTML
        elif isinstance(data, str):
            courts_html = data
            print("Response data is direct HTML string")
        
        print(f"Extracted courts HTML length: {len(courts_html)}")
        return courts_html

    def parse_court_options(self, html_content):
        """Parse court options from HTML content"""
        courts = []
        
        if not html_content or html_content.strip() == "":
            print("Empty HTML content provided to parse_court_options")
            return courts
            
        try:
            # Clean the HTML content
            html_content = html_content.strip()
            
            # If it starts with <option, it's already the select content we need
            if html_content.startswith('<option') or '<optgroup' in html_content:
                soup = BeautifulSoup(html_content, 'html.parser')
            else:
                # Try to find select element in the HTML
                soup = BeautifulSoup(html_content, 'html.parser')
                court_select = soup.find('select', {'id': 'court'})
                if court_select:
                    soup = court_select
                else:
                    # If no select found, treat the entire content as options
                    soup = BeautifulSoup(html_content, 'html.parser')
            
            current_group = "General"
            
            # Process all direct children to maintain group structure
            for element in soup.contents:
                if hasattr(element, 'name'):
                    if element.name == 'optgroup':
                        current_group = element.get('label', 'General')
                        print(f"Found optgroup: {current_group}")
                        
                        # Process options within this optgroup
                        for option in element.find_all('option', recursive=False):
                            court_data = self.process_court_option(option, current_group)
                            if court_data:
                                courts.append(court_data)
                    
                    elif element.name == 'option':
                        court_data = self.process_court_option(element, current_group)
                        if court_data:
                            courts.append(court_data)
            
            # Also try to find all options if the above method doesn't work
            if not courts:
                all_options = soup.find_all('option')
                for option in all_options:
                    if option.get('value') and option.get('value') != '':
                        court_data = self.process_court_option(option, "General")
                        if court_data:
                            courts.append(court_data)
            
            print(f"Successfully parsed {len(courts)} court options")
            return courts
            
        except Exception as e:
            print(f"Error in parse_court_options: {e}")
            import traceback
            traceback.print_exc()
            return []

    def process_court_option(self, option, group):
        """Process individual court option element"""
        try:
            if not option.get('value') or option.get('value') == '':
                return None
                
            court_value = option['value']
            court_text = option.get_text(strip=True)
            
            # Skip the "Select Court" option
            if court_text.lower() in ['select court', 'please select']:
                return None
            
            # Decode base64 court value to get details
            court_details = self.decode_court_value(court_value)
            
            court_data = {
                'value': court_value,
                'text': court_text,
                'group': group,
                'court_no': court_details.get('court_no', ''),
                'court_est_code': court_details.get('court_est_code', ''),
                'judge_name': court_details.get('judge_name', ''),
                'desgname': court_details.get('desgname', '')
            }
            
            return court_data
            
        except Exception as e:
            print(f"Error processing court option: {e}")
            return None

    def parse_court_html(self, html_content):
        """Parse court options from full HTML response - FALLBACK METHOD"""
        courts = []
        try:
            soup = BeautifulSoup(html_content, 'html.parser')
            court_select = soup.find('select', {'id': 'court'})
            
            if court_select:
                return self.parse_court_options(str(court_select))
            else:
                # Try to find any select with court options
                all_selects = soup.find_all('select')
                for select in all_selects:
                    options = select.find_all('option')
                    if len(options) > 1:  # More than just the default option
                        return self.parse_court_options(str(select))
            
            return courts
            
        except Exception as e:
            print(f"Error in parse_court_html: {e}")
            return []

    def decode_court_value(self, court_value):
        """Decode the base64 encoded court value to extract court details"""
        try:
            # The court value is base64 encoded JSON
            decoded_bytes = base64.b64decode(court_value)
            decoded_str = decoded_bytes.decode('utf-8')
            court_data = json.loads(decoded_str)
            
            return {
                'court_no': court_data.get('court_no', ''),
                'court_est_code': court_data.get('court_est_code', ''),
                'judge_name': court_data.get('judge_name', ''),
                'desgname': court_data.get('desgname', '')
            }
        except Exception as e:
            print(f"Error decoding court value: {e}")
            # Try to extract info from the text if decoding fails
            return {
                'court_no': '',
                'court_est_code': '',
                'judge_name': '',
                'desgname': ''
            }

    def get_captcha_data(self, soup=None):
        """Extract captcha data from the page"""
        try:
            if soup is None:
                url = f"{self.base_url}/cause-list-%e2%81%84-daily-board/"
                response = self.session.get(url, headers=self.headers)
                soup = BeautifulSoup(response.content, 'html.parser')
            
            captcha_data = {}
            captcha_img = soup.find('img', {'id': 'siwp_captcha_image_0'})
            if captcha_img:
                captcha_data['image_url'] = captcha_img.get('src')
                if captcha_data['image_url'].startswith('/'):
                    captcha_data['image_url'] = self.base_url + captcha_data['image_url']
                
                # Extract captcha ID
                captcha_id_input = soup.find('input', {'id': 'input_siwp_captcha_id_0'})
                if captcha_id_input:
                    captcha_data['captcha_id'] = captcha_id_input.get('value')
            
            # Extract token
            token_input = soup.find('input', {'name': lambda x: x and x.startswith('tok_')})
            if token_input:
                captcha_data['token_name'] = token_input.get('name')
                captcha_data['token_value'] = token_input.get('value')
            
            return captcha_data
            
        except Exception as e:
            print(f"Error getting captcha data: {e}")
            return {}

    def get_captcha_image(self, captcha_url):
        """Download captcha image and return as base64"""
        try:
            response = self.session.get(captcha_url, headers=self.headers)
            if response.status_code == 200:
                return base64.b64encode(response.content).decode('utf-8')
            return None
        except Exception as e:
            print(f"Error getting captcha image: {e}")
            return None

    def search_cause_list(self, form_data):
        """Search for cause list with provided form data"""
        try:
            url = f"{self.base_url}/wp-admin/admin-ajax.php"
            
            # Prepare form data for AJAX request
            payload = {
                'action': 'get_causes',
                'service_type': 'courtComplex',
                'est_code': form_data['court_complex'],
                'court': form_data['court_number'],
                'date': form_data['cause_list_date'],
                'cause_type': form_data['case_type'],  # 2 for Civil, 3 for Criminal
                'siwp_captcha_value': form_data['captcha'],
                'es_ajax_request': '1',
                'submit': 'Search'
            }
            
            # Add hidden fields if available
            if 'hidden_fields' in form_data:
                payload.update(form_data['hidden_fields'])
            
            # Add captcha tokens if available
            if 'captcha_id' in form_data:
                payload['scid'] = form_data['captcha_id']
            if 'token_name' in form_data and 'token_value' in form_data:
                payload[form_data['token_name']] = form_data['token_value']
            
            print(f"Sending search request for court complex: {form_data['court_complex']}")
            print(f"Court number: {form_data['court_number']}")
            print(f"Date: {form_data['cause_list_date']}")
            
            # Set specific headers for AJAX request
            ajax_headers = self.headers.copy()
            ajax_headers.update({
                'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                'Referer': f'{self.base_url}/cause-list-%e2%81%84-daily-board/',
                'Accept': 'application/json, text/javascript, */*; q=0.01',
                'X-Requested-With': 'XMLHttpRequest'
            })
            
            response = self.session.post(url, data=payload, headers=ajax_headers)
            print(f"Search response status: {response.status_code}")
            
            if response.status_code == 200:
                try:
                    data = response.json()
                    print(f"Search response keys: {data.keys()}")
                    
                    if data.get('success'):
                        # Extract cases from the HTML data
                        cases = self.extract_cases_from_html(data.get('data', ''))
                        
                        # Get court info from the decoded court value
                        court_info = self.decode_court_value(form_data['court_number'])
                        judge_name = court_info.get('judge_name', 'Unknown Judge')
                        
                        return {
                            'success': True,
                            'cases': cases,
                            'summary': f"Found {len(cases)} cases in the court of {judge_name}",
                            'debug_info': {
                                'total_cases': len(cases),
                                'judge_name': judge_name
                            }
                        }
                    else:
                        return {'success': False, 'error': data.get('message', 'Search failed')}
                except json.JSONDecodeError as e:
                    print(f"JSON decode error in search: {e}")
                    return {'success': False, 'error': 'Invalid response from server'}
            else:
                return {'success': False, 'error': f'HTTP {response.status_code}'}
                
        except Exception as e:
            print(f"Error in search_cause_list: {str(e)}")
            return {'success': False, 'error': str(e)}

    def extract_cases_from_html(self, html_content):
        """Extract case information from the HTML response - UPDATED VERSION"""
        cases = []
        
        if not html_content:
            print("Empty HTML content for case extraction")
            return cases
            
        try:
            soup = BeautifulSoup(html_content, 'html.parser')
            
            # Find all tables with class 'data-table-1'
            case_tables = soup.find_all('table', class_='data-table-1')
            print(f"Found {len(case_tables)} case tables")
            
            for table in case_tables:
                # Get the hearing type from caption
                caption = table.find('caption')
                hearing_type = caption.get_text(strip=True) if caption else "Unknown Type"
                
                print(f"Processing table with hearing type: {hearing_type}")
                
                # Extract rows from table body
                tbody = table.find('tbody')
                if tbody:
                    rows = tbody.find_all('tr')
                    print(f"Found {len(rows)} rows in table")
                    
                    for row in rows:
                        cells = row.find_all('td')
                        if len(cells) >= 4:
                            try:
                                # Extract data from each cell
                                serial_no = self.clean_text(cells[0].get_text(strip=True))
                                
                                # Case type/number - handle both with and without links
                                case_type_cell = cells[1]
                                case_link = case_type_cell.find('a', class_='viewCnrDetails')
                                if case_link:
                                    case_type_number = self.clean_text(case_link.get_text(strip=True))
                                    case_cnr = case_link.get('data-cno', '')
                                else:
                                    case_type_number = self.clean_text(case_type_cell.get_text(strip=True))
                                    case_cnr = ''
                                
                                party_name = self.clean_text(cells[2].get_text(strip=True))
                                advocate = self.clean_text(cells[3].get_text(strip=True))
                                
                                case_info = {
                                    'serial_no': serial_no,
                                    'case_type_number': case_type_number,
                                    'party_name': party_name,
                                    'advocate': advocate,
                                    'hearing_type': hearing_type,
                                    'case_cnr': case_cnr
                                }
                                
                                cases.append(case_info)
                                print(f"Added case: {serial_no} - {case_type_number}")
                                
                            except Exception as e:
                                print(f"Error processing row: {e}")
                                continue
                else:
                    print("No tbody found in table")
            
            print(f"Total cases extracted: {len(cases)}")
            return cases
            
        except Exception as e:
            print(f"Error extracting cases from HTML: {e}")
            import traceback
            traceback.print_exc()
            return []

    def refresh_captcha(self):
        """Refresh captcha and get new data"""
        try:
            # Get a fresh page to refresh captcha
            url = f"{self.base_url}/cause-list-%e2%81%84-daily-board/"
            response = self.session.get(url, headers=self.headers)
            soup = BeautifulSoup(response.content, 'html.parser')
            
            captcha_data = self.get_captcha_data(soup)
            if captcha_data.get('image_url'):
                captcha_b64 = self.get_captcha_image(captcha_data['image_url'])
                captcha_data['captcha_image'] = captcha_b64
            
            # Extract hidden fields again
            hidden_fields = {}
            hidden_inputs = soup.find_all('input', {'type': 'hidden'})
            for inp in hidden_inputs:
                if inp.get('name') and inp.get('value'):
                    hidden_fields[inp['name']] = inp['value']
            
            return {
                'success': True,
                'captcha_data': captcha_data,
                'hidden_fields': hidden_fields
            }
            
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def get_case_details(self, cino, hidden_fields=None, captcha_data=None):
        """Get detailed case information by CNR number"""
        try:
            url = f"{self.base_url}/wp-admin/admin-ajax.php"
            
            # Prepare payload for case details request
            payload = {
                'action': 'get_cnr_details',
                'cino': cino,
                'es_ajax_request': '1'
            }
            
            # Add hidden fields if available
            if hidden_fields:
                payload.update(hidden_fields)
            
            # Add captcha data if available
            if captcha_data:
                if 'captcha_id' in captcha_data:
                    payload['scid'] = captcha_data['captcha_id']
                if 'token_name' in captcha_data and 'token_value' in captcha_data:
                    payload[captcha_data['token_name']] = captcha_data['token_value']
            
            print(f"Fetching case details for CNR: {cino}")
            
            # Set specific headers for AJAX request
            ajax_headers = self.headers.copy()
            ajax_headers.update({
                'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                'Referer': f'{self.base_url}/cause-list-%e2%81%84-daily-board/',
                'Accept': 'application/json, text/javascript, */*; q=0.01',
                'X-Requested-With': 'XMLHttpRequest'
            })
            
            response = self.session.post(url, data=payload, headers=ajax_headers)
            print(f"Case details response status: {response.status_code}")
            
            if response.status_code == 200:
                try:
                    data = response.json()
                    print(f"Case details response keys: {data.keys()}")
                    
                    if data.get('success'):
                        # Parse the case details HTML
                        case_details = self.parse_case_details(data.get('data', ''))
                        case_details['cnr'] = cino
                        
                        return {
                            'success': True,
                            'case_details': case_details,
                            'raw_html': data.get('data', ''),
                            'debug_info': {
                                'cnr': cino,
                                'sections_found': len(case_details.get('sections', []))
                            }
                        }
                    else:
                        return {'success': False, 'error': data.get('message', 'Failed to fetch case details')}
                except json.JSONDecodeError as e:
                    print(f"JSON decode error in case details: {e}")
                    return {'success': False, 'error': 'Invalid response from server'}
            else:
                return {'success': False, 'error': f'HTTP {response.status_code}'}
                
        except Exception as e:
            print(f"Error in get_case_details: {str(e)}")
            return {'success': False, 'error': str(e)}

    def parse_case_details(self, html_content):
        """Parse case details from HTML response"""
        case_details = {
            'sections': [],
            'case_info': {},
            'parties': {},
            'history': [],
            'orders': [],
            'transfers': []
        }
        
        if not html_content:
            return case_details
            
        try:
            soup = BeautifulSoup(html_content, 'html.parser')
            
            # Extract basic case information
            case_details['case_info'] = self.extract_case_info(soup)
            
            # Extract parties information
            case_details['parties'] = self.extract_parties_info(soup)
            
            # Extract all sections
            sections = soup.find_all('div', class_='distTableContent')
            for section in sections:
                section_data = self.parse_section(section)
                if section_data:
                    case_details['sections'].append(section_data)
            
            # Extract case history
            case_details['history'] = self.extract_case_history(soup)
            
            # Extract orders
            case_details['orders'] = self.extract_orders(soup)
            
            # Extract transfer details
            case_details['transfers'] = self.extract_transfer_details(soup)
            
            print(f"Parsed case details: {len(case_details['sections'])} sections, {len(case_details['history'])} history entries")
            
            return case_details
            
        except Exception as e:
            print(f"Error parsing case details: {e}")
            return case_details

    def extract_case_info(self, soup):
        """Extract basic case information"""
        case_info = {}
        
        try:
            # Case details table
            case_table = soup.find('table', {'caption': 'Case Details'})
            if case_table:
                rows = case_table.find_all('tr')
                for row in rows[1:]:  # Skip header row
                    cells = row.find_all('td')
                    if len(cells) >= 6:
                        case_info.update({
                            'case_type': self.clean_text(cells[0].get_text()),
                            'filing_number': self.clean_text(cells[1].get_text()),
                            'filing_date': self.clean_text(cells[2].get_text()),
                            'registration_number': self.clean_text(cells[3].get_text()),
                            'registration_date': self.clean_text(cells[4].get_text()),
                            'cnr_number': self.clean_text(cells[5].get_text())
                        })
            
            # Case status table
            status_table = soup.find('table', {'caption': 'Case Status'})
            if status_table:
                rows = status_table.find_all('tr')
                for row in rows[1:]:  # Skip header row
                    cells = row.find_all('td')
                    if len(cells) >= 5:
                        case_info.update({
                            'first_hearing_date': self.clean_text(cells[0].get_text()),
                            'next_hearing_date': self.clean_text(cells[1].get_text()),
                            'case_status': self.clean_text(cells[2].get_text()),
                            'stage_of_case': self.clean_text(cells[3].get_text()),
                            'court_number_judge': self.clean_text(cells[4].get_text())
                        })
            
            return case_info
            
        except Exception as e:
            print(f"Error extracting case info: {e}")
            return case_info

    def extract_parties_info(self, soup):
        """Extract petitioner and respondent information"""
        parties = {'petitioners': [], 'respondents': []}
        
        try:
            # Find the parties section
            parties_section = soup.find('div', class_='border box bg-white')
            if parties_section:
                # Extract petitioners
                petitioner_heading = parties_section.find('h5', string=lambda text: 'Petitioner' in text if text else False)
                if petitioner_heading:
                    petitioner_div = petitioner_heading.find_next('div', class_='Petitioner')
                    if petitioner_div:
                        for li in petitioner_div.find_all('li'):
                            party_text = self.clean_text(li.get_text())
                            parties['petitioners'].append(party_text)
                
                # Extract respondents
                respondent_heading = parties_section.find('h5', string=lambda text: 'Respondent' in text if text else False)
                if respondent_heading:
                    respondent_div = respondent_heading.find_next('div', class_='respondent')
                    if respondent_div:
                        for li in respondent_div.find_all('li'):
                            party_text = self.clean_text(li.get_text())
                            parties['respondents'].append(party_text)
            
            return parties
            
        except Exception as e:
            print(f"Error extracting parties info: {e}")
            return parties

    def extract_case_history(self, soup):
        """Extract case history"""
        history = []
        
        try:
            history_table = soup.find('table', {'caption': 'Case History'})
            if history_table:
                rows = history_table.find_all('tr')
                for row in rows[1:]:  # Skip header row
                    cells = row.find_all('td')
                    if len(cells) >= 5:
                        history_entry = {
                            'registration_number': self.clean_text(cells[0].get_text()),
                            'judge': self.clean_text(cells[1].get_text()),
                            'business_date': self.clean_text(cells[2].get_text()),
                            'hearing_date': self.clean_text(cells[3].get_text()),
                            'purpose': self.clean_text(cells[4].get_text())
                        }
                        history.append(history_entry)
            
            return history
            
        except Exception as e:
            print(f"Error extracting case history: {e}")
            return history

    def extract_orders(self, soup):
        """Extract orders information"""
        orders = []
        
        try:
            orders_table = soup.find('table', {'caption': 'Orders'})
            if orders_table:
                rows = orders_table.find_all('tr')
                for row in rows[1:]:  # Skip header row
                    cells = row.find_all('td')
                    if len(cells) >= 3:
                        order_links = cells[2].find_all('a')
                        order_link = order_links[0].get('href') if order_links else None
                        
                        order_entry = {
                            'order_number': self.clean_text(cells[0].get_text()),
                            'order_date': self.clean_text(cells[1].get_text()),
                            'order_details': self.clean_text(cells[2].get_text()),
                            'order_link': order_link
                        }
                        orders.append(order_entry)
            
            return orders
            
        except Exception as e:
            print(f"Error extracting orders: {e}")
            return orders

    def extract_transfer_details(self, soup):
        """Extract case transfer details"""
        transfers = []
        
        try:
            transfer_table = soup.find('table', {'caption': lambda text: 'Transfer' in text if text else False})
            if transfer_table:
                rows = transfer_table.find_all('tr')
                for row in rows[1:]:  # Skip header row
                    cells = row.find_all('td')
                    if len(cells) >= 4:
                        transfer_entry = {
                            'registration_number': self.clean_text(cells[0].get_text()),
                            'transfer_date': self.clean_text(cells[1].get_text()),
                            'from_court': self.clean_text(cells[2].get_text()),
                            'to_court': self.clean_text(cells[3].get_text())
                        }
                        transfers.append(transfer_entry)
            
            return transfers
            
        except Exception as e:
            print(f"Error extracting transfer details: {e}")
            return transfers

    def parse_section(self, section):
        """Parse individual section of case details"""
        try:
            caption = section.find('caption')
            if not caption:
                return None
                
            section_title = self.clean_text(caption.get_text())
            table = section.find('table')
            
            if not table:
                return None
                
            # Extract table data
            headers = []
            rows_data = []
            
            # Get headers
            header_row = table.find('thead').find('tr') if table.find('thead') else table.find('tr')
            if header_row:
                headers = [self.clean_text(th.get_text()) for th in header_row.find_all('th')]
            
            # Get rows
            tbody = table.find('tbody')
            if tbody:
                rows = tbody.find_all('tr')
            else:
                rows = table.find_all('tr')[1:]  # Skip header row
            
            for row in rows:
                cells = row.find_all('td')
                row_data = {
                    'cells': [self.clean_text(cell.get_text()) for cell in cells],
                    'links': [{'text': self.clean_text(link.get_text()), 'href': link.get('href')} 
                             for cell in cells for link in cell.find_all('a')]
                }
                rows_data.append(row_data)
            
            return {
                'title': section_title,
                'headers': headers,
                'rows': rows_data
            }
            
        except Exception as e:
            print(f"Error parsing section: {e}")
            return None

    def clean_text(self, text):
        """Clean and normalize text"""
        if not text:
            return "N/A"
        # Remove extra whitespace and normalize
        return ' '.join(text.split())

# Initialize scraper
scraper = CourtScraper()

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/init')
def api_init():
    """Get initial form data"""
    data = scraper.get_initial_data()
    if data['success']:
        # Get captcha image
        if data['captcha_data'].get('image_url'):
            captcha_b64 = scraper.get_captcha_image(data['captcha_data']['image_url'])
            data['captcha_data']['captcha_image'] = captcha_b64
            
        # Debug information
        print(f"Found {len(data['court_complexes'])} court complexes")
        
    return jsonify(data)

@app.route('/api/court-lists', methods=['POST'])
def api_court_lists():
    """Get court lists via AJAX like real website"""
    request_data = request.json
    court_complex = request_data.get('court_complex')
    cause_type = request_data.get('cause_type', 2)
    hidden_fields = request_data.get('hidden_fields', {})
    captcha_data = request_data.get('captcha_data', {})
    
    result = scraper.get_court_lists(court_complex, cause_type, hidden_fields, captcha_data)
    return jsonify(result)

@app.route('/api/refresh-captcha')
def api_refresh_captcha():
    """Refresh captcha"""
    result = scraper.refresh_captcha()
    return jsonify(result)

@app.route('/api/search', methods=['POST'])
def api_search():
    """Search for cause list"""
    form_data = request.json
    result = scraper.search_cause_list(form_data)
    return jsonify(result)

@app.route('/api/case-details', methods=['POST'])
def api_case_details():
    """Get detailed case information by CNR number"""
    request_data = request.json
    cino = request_data.get('cino')
    hidden_fields = request_data.get('hidden_fields', {})
    captcha_data = request_data.get('captcha_data', {})
    
    result = scraper.get_case_details(cino, hidden_fields, captcha_data)
    return jsonify(result)

if __name__ == '__main__':
    app.run(debug=True, port=5000)