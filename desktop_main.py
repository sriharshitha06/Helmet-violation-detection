import os
import sys
import threading
import webview
import time

# Ensure project root is in python path
project_root = os.path.dirname(os.path.abspath(__file__))
if project_root not in sys.path:
    sys.path.append(project_root)

# Import the main Flask application
from src.web.app import app, start_background_stream

def start_server():
    """Starts the Flask server in a background thread."""
    start_background_stream()
    # Turn off reloader because it spawns child processes which interact poorly with webview
    app.run(host='127.0.0.1', port=5000, debug=False, use_reloader=False)

def main():
    print("Starting Smart Helmet Desktop Application...")
    
    # Start the backend Flask server
    server_thread = threading.Thread(target=start_server)
    server_thread.daemon = True
    server_thread.start()
    
    # Give the server a moment to spin up before opening the window
    time.sleep(1)
    
    # Create and launch the native desktop window pointing to our local server
    window = webview.create_window(
        title='Smart Helmet & ANPR Violation System',
        url='http://127.0.0.1:5000',
        width=1200,
        height=800,
        resizable=True,
        min_size=(800, 600)
    )
    
    # This call blocks until the window is closed
    webview.start(private_mode=False)
    
    print("Desktop Application closed. Shutting down system...")
    sys.exit(0)

if __name__ == '__main__':
    main()
