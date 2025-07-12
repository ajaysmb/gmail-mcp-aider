import csv

# Data extracted from the emails
uber_trips = [
    {"DateTime": "Fri, 11 Jul 2025 17:32:56 +0000", "Cost": "₹199.95"},
    {"DateTime": "Fri, 11 Jul 2025 05:23:41 +0000", "Cost": "₹57.00"},
    {"DateTime": "Thu, 10 Jul 2025 05:13:23 +0000", "Cost": "₹50.00"},
    {"DateTime": "Wed, 09 Jul 2025 15:44:03 +0000", "Cost": "₹124.15"},
    {"DateTime": "Wed, 09 Jul 2025 05:13:00 +0000", "Cost": "₹55.00"},
]

# Create CSV file with utf-8 encoding
with open('uber_trips.csv', mode='w', newline='', encoding='utf-8') as file:
    fieldnames = ['DateTime', 'Cost']
    writer = csv.DictWriter(file, fieldnames=fieldnames)
    
    writer.writeheader()
    for trip in uber_trips:
        writer.writerow(trip)
