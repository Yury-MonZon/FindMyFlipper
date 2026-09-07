#!/usr/bin/env python3
import argparse
import base64
import datetime
import glob
import json
import os
import sqlite3
import struct
import requests
import subprocess
import sys
from Decryptor import Decryptor
from cores.pypush_gsa_icloud import icloud_login_mobileme, generate_anisette_headers
script_name = 'advanced_map_loc.py'


def decode_tag(data):
    latitude = struct.unpack(">i", data[0:4])[0] / 10000000.0
    longitude = struct.unpack(">i", data[4:8])[0] / 10000000.0
    confidence = int.from_bytes(data[8:9], "big")
    status = int.from_bytes(data[9:10], "big")
    return {'lat': latitude, 'lon': longitude, 'conf': confidence, 'status': status}

def getAuth(regenerate=False, second_factor='sms'):
    CONFIG_PATH = os.path.dirname(os.path.realpath(__file__)) + "/keys/auth.json"
    if os.path.exists(CONFIG_PATH) and not regenerate:
        with open(CONFIG_PATH, "r") as f:
            j = json.load(f)
    else:
        mobileme = icloud_login_mobileme(second_factor=second_factor)
        j = {'dsid': mobileme['dsid'],
             'searchPartyToken': mobileme['delegates']['com.apple.mobileme']['service-data']['tokens']['searchPartyToken']}
        with open(CONFIG_PATH, "w") as f:
            json.dump(j, f)
    return (j['dsid'], j['searchPartyToken'])

if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser()
        window_group = parser.add_mutually_exclusive_group()
        window_group.add_argument('-H', '--hours', help='only show reports on the map from these last N hours (default: 24)', type=int, default=24)
        window_group.add_argument('-D', '--days', help='only show reports on the map from these last N days (overrides --hours)', type=int)
        window_group.add_argument('-ALL', '--all', help='show every locally stored report on the map, not just a recent window', action='store_true')
        parser.add_argument('-p', '--prefix', help='only use keyfiles starting with this prefix', default='')
        parser.add_argument('-r', '--regen', help='regenerate search-party-token', action='store_true')
        parser.add_argument('-t', '--trusteddevice', help='use trusted device for 2FA instead of SMS', action='store_true')
        args = parser.parse_args()
        if args.days is not None:
            args.hours = args.days * 24

        sq3db = sqlite3.connect(os.path.dirname(os.path.realpath(__file__)) + '/keys/reports.db')
        sq3 = sq3db.cursor()

        privkeys = {}
        names = {}
        for keyfile in glob.glob(os.path.dirname(os.path.realpath(__file__)) + '/keys/' + args.prefix + '*.keys'):
            with open(keyfile) as f:
                hashed_adv = priv = ''
                name = os.path.basename(keyfile)[len(args.prefix):-5]
                for line in f:
                    key = line.rstrip('\n').split(': ')
                    if key[0] == 'Private key':
                        priv = key[1]
                    elif key[0] == 'Hashed adv key':
                        hashed_adv = key[1]
                if priv and hashed_adv:
                    privkeys[hashed_adv] = priv
                    names[hashed_adv] = name
                else:
                    print(f"Couldn't find key pair in {keyfile}")

        unixEpoch = int(datetime.datetime.now().timestamp())
        # Always ask Apple for everything it still has -- its own retention window
        # caps this anyway, and fetching less just means reports age out of Apple's
        # servers before we ever pull them down (see the run_me.sh comment on this).
        fetch_startdate = 0
        # What actually gets drawn on the map: a recent window by default, or
        # everything stored locally so far when -ALL is passed.
        display_startdate = 0 if args.all else unixEpoch - (60 * 60 * args.hours)
        data = {"search": [{"startDate": fetch_startdate * 1000, "endDate": unixEpoch * 1000, "ids": list(names.keys())}]}

        r = requests.post("https://gateway.icloud.com/acsnservice/fetch",
                          auth=getAuth(regenerate=args.regen,
                                       second_factor='trusted_device' if args.trusteddevice else 'sms'),
                          headers=generate_anisette_headers(),
                          json=data)
        res = json.loads(r.content.decode())['results']
        print(f'{r.status_code}: {len(res)} reports received.')
        res = json.loads(r.content.decode())['results']

        ordered = []
        found = set()
        sq3.execute('''CREATE TABLE IF NOT EXISTS reports (
        id_short TEXT, timestamp INTEGER, datePublished INTEGER, payload TEXT,
        id TEXT, statusCode INTEGER, lat TEXT, lon TEXT, conf INTEGER, status INTEGER
, PRIMARY KEY(id_short,timestamp));''')
        existing_columns = [row[1] for row in sq3.execute('PRAGMA table_info(reports)').fetchall()]
        if 'status' not in existing_columns:
            sq3.execute('ALTER TABLE reports ADD COLUMN status INTEGER DEFAULT 0')

        for report in res:
            priv = int.from_bytes(base64.b64decode(privkeys[report['id']]), byteorder='big')
            data = base64.b64decode(report['payload'])
            timestamp = int.from_bytes(data[0:4], 'big') + 978307200

            if timestamp >= fetch_startdate:
                decryptor = Decryptor(data, priv)
                decrypted = decryptor.Decrypt()
                tag = decode_tag(decrypted)
                tag['timestamp'] = timestamp
                tag['isodatetime'] = datetime.datetime.fromtimestamp(timestamp).isoformat()
                tag['key'] = names[report['id']]
                tag['goog'] = 'https://maps.google.com/maps?q=' + str(tag['lat']) + ',' + str(tag['lon'])
                found.add(tag['key'])
                ordered.append(tag)

                # SQL Injection Mitigation
                query = "INSERT OR REPLACE INTO reports VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                parameters = (names[report['id']], timestamp, report.get('datePublished', 0), report['payload'], report['id'],
                              report.get('statusCode', 0), str(tag['lat']), str(tag['lon']), tag['conf'], tag['status'])
                sq3.execute(query, parameters)

        print(f'{len(ordered)} new reports fetched.')
        ordered.sort(key=lambda item: item.get('timestamp'))
        for rep in ordered:
            print(rep)
        print(f'found:   {list(found)}')

        # Rebuild the full point set for the map from everything stored locally
        # within the display window, not just this fetch's results -- reports.db
        # accumulates across runs, so this shows the tag's full recent history.
        ordered = [
            {
                'lat': float(lat), 'lon': float(lon), 'conf': conf, 'status': status or 0,
                'timestamp': timestamp,
                'isodatetime': datetime.datetime.fromtimestamp(timestamp).isoformat(),
                'key': id_short,
                'goog': f'https://maps.google.com/maps?q={lat},{lon}',
            }
            for id_short, timestamp, lat, lon, conf, status in sq3.execute(
                'SELECT id_short, timestamp, lat, lon, conf, status FROM reports WHERE timestamp >= ? ORDER BY timestamp',
                (display_startdate,))
        ]
        window_desc = 'all available' if args.all else f'the last {args.hours}h'
        print(f'{len(ordered)} total reports in {window_desc} used for the map.')
        print(f'missing: {[key for key in names.values() if key not in found]}')

        if r.status_code == 200 and len(ordered) == 0:
            print()
            print("No reports have been uploaded yet. Bring your Flipper to a more populated area and try again.")
            print("For best results, lower the interval to 1 second and increase power to 6 dBm.")
            print("This is not an error! Just be patient or check to make sure the correct .key file is being used.")
            print()
        else:
            print("Reports have been successfully retrieved.")
            # Exporting the processed data to a JSON file
            with open("data.json", "w") as json_file:
                json.dump(ordered, json_file, indent=4)
            
            print("Data has been successfully exported to 'data.json'.")

            result = subprocess.run([sys.executable, script_name], capture_output=True, text=True)
            if result.returncode == 0:
                print("Script ran successfully!")
                print("Output:", result.stdout)
            else:
                print("Script encountered an error.")
                print("Error:", result.stderr)
                
        sq3db.commit()
        sq3db.close()
        
    except Exception as e:
        if str(e) == "AuthenticationError":
            print("Authentication failed. Please check your Apple ID credentials.")
        else:
            print(e)
