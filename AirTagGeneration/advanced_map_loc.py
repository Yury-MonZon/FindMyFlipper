import json
import pandas as pd
import folium
from folium.plugins import AntPath
from datetime import datetime


def format_time(seconds):
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    seconds = seconds % 60
    return f"{int(hours)}h {int(minutes)}m {int(seconds)}s"

BATTERY_LABELS = {0: "Full", 1: "Medium", 2: "Low", 3: "Critical"}

def battery_label(status):
    # Top 2 bits of the status byte encode battery level (Find My accessory protocol)
    return BATTERY_LABELS.get((int(status) >> 6) & 0x3, "Unknown")

with open("data.json", "r") as file:
    data = json.load(file)


sorted_data = sorted(data, key=lambda x: x["timestamp"])

df = pd.DataFrame(sorted_data)

df['datetime'] = pd.to_datetime(df['isodatetime'])
df['time_diff'] = df['datetime'].diff().dt.total_seconds()
average_time_diff = df['time_diff'][1:].mean()
time_diff_total = (df.iloc[-1]['datetime'] - df.iloc[0]['datetime']).total_seconds()

formatted_total_time = format_time(time_diff_total)
formatted_avg_time = format_time(average_time_diff)

start_timestamp = df.iloc[0]['datetime'].strftime('%Y-%m-%d %H:%M:%S')
simple_start_timestamp = df.iloc[0]['datetime'].strftime('%m-%d-%y')
end_timestamp = df.iloc[-1]['datetime'].strftime('%Y-%m-%d %H:%M:%S')

ping_count = df.shape[0]

# sanity check before plotting
if not df.empty:
    map_center = [df.iloc[0]['lat'], df.iloc[0]['lon']]
    m = folium.Map(location=map_center, zoom_start=13)

    latlon_pairs = list(zip(df['lat'], df['lon']))
    ant_path = AntPath(locations=latlon_pairs, dash_array=[10, 20], delay=1000, color='red', weight=5, pulse_color='black')
    m.add_child(ant_path)

    # Location markers look good, click to see timestamp
    for index, row in df.iterrows():
        battery = battery_label(row['status']) if 'status' in row else 'Unknown'
        if index == 0: # First marker
            folium.Marker([row['lat'], row['lon']], popup=f"Timestamp: {row['isodatetime']} Start Point<br>Battery: {battery}", tooltip=f"Start Point", icon=folium.Icon(color='green')).add_to(m)
        elif index == len(df) - 1: # Last marker
            folium.Marker([row['lat'], row['lon']], popup=f"Timestamp: {row['isodatetime']} End Point<br>Battery: {battery}", tooltip=f"End Point", icon=folium.Icon(color='red')).add_to(m)
        else: # Other markers
            folium.Marker([row['lat'], row['lon']], popup=f"Timestamp: {row['isodatetime']}<br>Battery: {battery}", tooltip=f"Point {index+1}").add_to(m)

    # Pulsing halo on the last point so it stands out among dense clusters of markers.
    # pointer-events:none lets clicks pass through to the pin marker underneath.
    last_row = df.iloc[-1]
    pulse_style = '''
     <style>
     .findmy-pulse { position: relative; width: 0; height: 0; pointer-events: none; }
     .findmy-pulse .ring {
         position: absolute; left: -18px; top: -18px; width: 36px; height: 36px;
         border-radius: 50%; background: rgba(220,20,20,0.45);
         animation: findmy-pulse-anim 1.6s ease-out infinite;
     }
     .findmy-pulse .core {
         position: absolute; left: -6px; top: -6px; width: 12px; height: 12px;
         border-radius: 50%; background: #d81b1b; border: 2px solid white;
         box-shadow: 0 0 4px rgba(0,0,0,0.6);
     }
     @keyframes findmy-pulse-anim {
         0%   { transform: scale(0.4); opacity: 0.9; }
         100% { transform: scale(1.8); opacity: 0; }
     }
     </style>
     '''
    m.get_root().html.add_child(folium.Element(pulse_style))
    folium.Marker(
        [last_row['lat'], last_row['lon']],
        icon=folium.DivIcon(html='<div class="findmy-pulse"><div class="ring"></div><div class="core"></div></div>'),
    ).add_to(m)

    last_battery = battery_label(df.iloc[-1]['status']) if 'status' in df.columns else 'Unknown'

    title_and_info_html = f'''
     <h3 align="center" style="font-size:20px; margin-top:10px;"><b>FindMy Flipper Location Mapper</b></h3>
     <div style="position: fixed; bottom: 50px; left: 50px; width: 300px; height: 180px; z-index:9999; font-size:14px; background-color: white; padding: 10px; border-radius: 10px; box-shadow: 0 0 5px rgba(0,0,0,0.5);">
     <b>Location Summary</b><br>
     Start: {start_timestamp}<br>
     End: {end_timestamp}<br>
     Number of Location Pings: {ping_count}<br>
     Total Time: {formatted_total_time}<br>
     Average Time Between Pings: {formatted_avg_time}<br>
     Last Known Battery: {last_battery}<br>
     Created by Matthew KuKanich and luu176<br>
     </div>
     '''
    m.get_root().html.add_child(folium.Element(title_and_info_html))
    
    filename = f'LocationMap_{simple_start_timestamp}.html'
    m.save(filename)
    print(f"map info generated! Open '{filename}' in a web browser to view.")

else:
    print("No data available to plot.")
    
