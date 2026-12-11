#!/usr/bin/env python3
"""Live request tracker for Splash dashboard.
Parses the Splash serve log to track active requests and their progress.
"""
import re
import time
import threading
from collections import defaultdict

class RequestTracker:
    def __init__(self, log_path):
        self.log_path = log_path
        self.lock = threading.Lock()
        self.active_requests = {}  # request_id -> {start_time, input_tokens, cached_tokens, ...}
        self.completed_requests = []  # Recent completed requests (last 50)
        
    def parse_log_line(self, line):
        """Parse a single log line and update state."""
        # Started line: "Started · request 185 · input 209,445 · cached 208,512 · ..."
        started_match = re.search(
            r'Started · request (\d+) · input ([\d,]+) · cached ([\d,]+)',
            line
        )
        if started_match:
            req_id = int(started_match.group(1))
            input_tokens = int(started_match.group(2).replace(',', ''))
            cached_tokens = int(started_match.group(3).replace(',', ''))
            
            with self.lock:
                self.active_requests[req_id] = {
                    'id': req_id,
                    'start_time': time.time(),
                    'input_tokens': input_tokens,
                    'cached_tokens': cached_tokens,
                    'status': 'prefilling',
                    'output_tokens': 0,
                    'tok_s': 0,
                }
            return
        
        # Done line: "Done · request 185 · input 209,445 · cached 208,512 · output 326 · TTFT 0.2s · 271.5 tok/s · 4.3 tok/cycle"
        done_match = re.search(
            r'Done · request (\d+) · input ([\d,]+) · cached ([\d,]+) · output (\d+) ·.*?([\d.]+) tok/s',
            line
        )
        if done_match:
            req_id = int(done_match.group(1))
            input_tokens = int(done_match.group(2).replace(',', ''))
            cached_tokens = int(done_match.group(3).replace(',', ''))
            output_tokens = int(done_match.group(4))
            tok_s = float(done_match.group(5))
            
            with self.lock:
                if req_id in self.active_requests:
                    req = self.active_requests.pop(req_id)
                    req['status'] = 'completed'
                    req['output_tokens'] = output_tokens
                    req['tok_s'] = tok_s
                    req['end_time'] = time.time()
                    req['duration_s'] = req['end_time'] - req['start_time']
                    
                    # Add to completed list (keep last 50)
                    self.completed_requests.append(req)
                    if len(self.completed_requests) > 50:
                        self.completed_requests = self.completed_requests[-50:]
            return
        
        # TTFT line: "TTFT of request 185: 186.371 ms: own prefill 185.581..."
        ttft_match = re.search(r'TTFT of request (\d+): ([\d.]+) ms', line)
        if ttft_match:
            req_id = int(ttft_match.group(1))
            ttft_ms = float(ttft_match.group(2))
            
            with self.lock:
                if req_id in self.active_requests:
                    self.active_requests[req_id]['status'] = 'generating'
                    self.active_requests[req_id]['ttft_ms'] = ttft_ms
            return
    
    def get_active_requests(self):
        """Get list of currently active requests with estimated progress."""
        with self.lock:
            now = time.time()
            result = []
            
            for req_id, req in self.active_requests.items():
                elapsed = now - req['start_time']
                
                # Estimate progress based on status
                if req['status'] == 'prefilling':
                    # Prefill progress: estimate based on input_tokens / prefill_speed
                    # Splash prefill speed is ~5000-6000 tok/s
                    estimated_progress = min(95, (elapsed * 5500) / req['input_tokens'] * 100) if req['input_tokens'] > 0 else 0
                    processed_tokens = int(estimated_progress / 100 * req['input_tokens'])
                    total_tokens = req['input_tokens']
                    
                elif req['status'] == 'generating':
                    # Decode progress: we don't know max_tokens, so show elapsed time and current speed
                    # Estimate tokens generated so far based on decode speed
                    estimated_tokens = int(elapsed * 350)  # ~350 tok/s average
                    processed_tokens = estimated_tokens
                    total_tokens = estimated_tokens + 100  # Assume ~100 more tokens to go (rough estimate)
                    estimated_progress = min(95, (estimated_tokens / total_tokens) * 100)
                    
                else:
                    estimated_progress = 0
                    processed_tokens = 0
                    total_tokens = 0
                
                result.append({
                    'id': req_id,
                    'status': req['status'],
                    'input_tokens': req['input_tokens'],
                    'cached_tokens': req['cached_tokens'],
                    'output_tokens': req.get('output_tokens', 0),
                    'elapsed_s': elapsed,
                    'tok_s': req.get('tok_s', 0),
                    'ttft_ms': req.get('ttft_ms', 0),
                    'estimated_progress': estimated_progress,
                    'processed_tokens': processed_tokens,
                    'total_tokens': total_tokens,
                })
            
            return sorted(result, key=lambda x: x['id'])
    
    def get_recent_completed(self, limit=10):
        """Get recently completed requests."""
        with self.lock:
            return self.completed_requests[-limit:]
    
    def tail_log(self):
        """Tail the log file and parse new lines. Run in background thread."""
        try:
            with open(self.log_path, 'r') as f:
                # Seek to end of file
                f.seek(0, 2)
                
                while True:
                    line = f.readline()
                    if line:
                        self.parse_log_line(line.strip())
                    else:
                        time.sleep(0.5)  # Poll every 500ms when no new lines
        except FileNotFoundError:
            print(f"Log file not found: {self.log_path}")
        except Exception as e:
            print(f"Error tailing log: {e}")

# Global instance
_tracker = None

def get_tracker():
    global _tracker
    if _tracker is None:
        import os
        log_path = os.path.expanduser("~/.omlx/staging/splash-prod-serve.log")
        _tracker = RequestTracker(log_path)
        
        # Start tailing in background
        thread = threading.Thread(target=_tracker.tail_log, daemon=True)
        thread.start()
    
    return _tracker