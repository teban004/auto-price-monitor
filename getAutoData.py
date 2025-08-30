import logging
from bs4 import BeautifulSoup
import requests
import configparser
import psycopg2
from psycopg2.extras import DictCursor
from playwright.sync_api import sync_playwright

# Constants
HEADERS = { # Mimic a real browser user-agent
    "User-Agent": "Mozilla/5.0 (compatible; VehicleScraper/1.0; +https://internetdomain.com/bot)"
}

logging.basicConfig(filename='logs/auto-price-monitor.log',
                    filemode='a',
                    format='%(asctime)s - %(levelname)s - %(message)s',
                    datefmt='%H:%M:%S',
                    level=logging.DEBUG)
logger = logging.getLogger(__name__)

# Function to parse the HTML content and extract data
def parse_vehicle_page(url):
    """Scrape and parse vehicle details from given URL."""
    try:
        with sync_playwright() as p:
            # Launch the browser with Chromium
            browser = p.chromium.launch(headless=True, executable_path='/usr/bin/chromium')
            page = browser.new_page()

            # Fetch the web page content
            logger.info(f'Navigating to {url}')
            page.goto(url)

            # Give the page time to load all JavaScript content
            page.wait_for_load_state('networkidle')

            # Get the rendered page content
            web_content = page.content()
            with open('vehicle_page.html', 'w') as f:
                f.write(web_content)
            
            # Close the browser
            browser.close()

            # Parse the web page content
            soup = BeautifulSoup(web_content, 'html.parser')

            data = {}

            # Extract price
            price_section = soup.find('p', {'class': 'hero-price'})
            if price_section is None:
                logger.error(f'Price section not found on the page.')
                return None
            price_text = price_section.get_text().strip().replace('$', '').replace(',', '')
            try:
                price = float(price_text)
            except ValueError:
                logger.error(f'Invalid price format: {price_text}')
                return None
            logger.info(f'Found price: {price}')
            data['price'] = price

            #spec_keys to find
            spec_keys_to_find = {
                "Kilometres",
                "Status",
                "Trim",
                "Body Type",
                "Engine",
                "Transmission",
                "Drivetrain",
                "Exterior Colour",
                "Interior Colour",
                "Passengers",
                "Doors",
                "Fuel Type"
            }

            # Extract vehicle details from the page
            spec_keys = soup.find_all('span', id=lambda x: x and x.startswith('spec-key-'))
            for key in spec_keys:
                key_text = key.get_text(strip=True)
                if key_text in spec_keys_to_find:
                    value_span = key.find_next_sibling('span', id=lambda x: x and x.startswith('spec-value-'))
                    if value_span:
                        value_text = value_span.get_text(strip=True)
                        data[key_text.lower().replace(" ", "_")] = value_text
            logger.info(f'Extracted data: {data}')

            

    except Exception as e:
        logger.error(f'An error occurred: {e}')
        return None            

# Function to update the database with new data
def update_vehicle_data(vehicle_id, data):
    """Update vehicle data if there are changes."""
    try:
        db_config = read_db_config() # Read DB config

        conn = connect_to_db(db_config) # Connect to DB

        if conn is None:
            logging.error("Failed to connect to the database.")
            return
        try:
            with conn.cursor() as cur:
                # Insert price history only if price has changed
                cur.execute("""
                    INSERT INTO vehicle_prices (vehicle_id, base_price, recorded_at)
                    SELECT %s, %s, CURRENT_TIMESTAMP
                    WHERE NOT EXISTS (
                        SELECT 1 FROM vehicle_prices
                        WHERE vehicle_id = %s AND base_price = %s
                        ORDER BY recorded_at DESC LIMIT 1
                    )
                """, (vehicle_id, data.get("price"), vehicle_id, data.get("price")))
                conn.commit()

                # Update mileage, condition, or vin only if changed
                cur.execute("""
                    UPDATE vehicles
                    SET mileage = %s, color = %s, last_updated = CURRENT_TIMESTAMP
                    WHERE vehicle_id = %s AND (mileage IS DISTINCT FROM %s OR color IS DISTINCT FROM %s)
                """, (data.get("mileage"), data.get("color"), vehicle_id, data.get("mileage"), data.get("color")))
                conn.commit()
                logging.info(f"Updated vehicle {vehicle_id} with new data.")
        finally:
            conn.close()
    except Exception as e:
        logging.error(f"Database error: {e}")
        return None

# Function to read database configuration
def read_db_config(filename='config.ini', section='postgresql'):
    """ Read database configuration from a file """
    try:
        parser = configparser.ConfigParser()
        parser.read(filename)
    except FileNotFoundError:
        raise Exception(f'Configuration file {filename} not found.')
    except configparser.Error as e:
        raise Exception(f'Error reading configuration file: {e}')
    except Exception as e:
        raise Exception(f'Unexpected error: {e}')

    # Get section, default to postgresql
    db_config = {}
    if parser.has_section(section):
        params = parser.items(section)
        for param in params:
            db_config[param[0]] = param[1]
    else:
        raise Exception(f'Section {section} not found in the {filename} file')

    return db_config

# Function to get a database connection
def connect_to_db(db_config):
    """ Connect to the PostgreSQL database server """
    try:
        conn = psycopg2.connect(**db_config)
        return conn
    except psycopg2.DatabaseError as e:
        logging.error(f"Database connection error: {e}")
        return None

# Function to fetch vehicles from the database
def fetch_vehicles():
    try:
        db_config = read_db_config() # Read DB config

        conn = connect_to_db(db_config) # Connect to DB

        if conn is None:
            logging.error("Failed to connect to the database.")
            return
        try:
            """Fetch list of vehicles with URLs from the database."""
            with conn.cursor(cursor_factory=DictCursor) as cur:
                cur.execute("SELECT vehicle_id, source_url FROM vehicles WHERE keep_monitoring = TRUE")
                return cur.fetchall()
        finally:
            conn.close()
    except Exception as e:
        logging.error(f"Database error: {e}")
        return []

# Main function to orchestrate the scraping and updating
def main():
    vehicles = fetch_vehicles()
    for v in vehicles:
        vehicle_id, url = v["vehicle_id"], v["source_url"]
        logging.info(f"Processing vehicle {vehicle_id} from {url}")
        data = parse_vehicle_page(url)
        if data:
            update_vehicle_data(vehicle_id, data)

if __name__ == "__main__":
    main()