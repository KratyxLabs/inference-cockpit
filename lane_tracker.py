#!/usr/bin/env python3
"""Live per-lane tracker for Splash dashboard.
Parses the Splash serve log to track active requests and estimate per-lane tok/s.
"""
import re
import time
import threading
from collections import defaultdict

class LaneTracker:
    # Completed lanes stay visible this long (brief "Done" flash) before removal.
    # Their slot is freed IMMEDIATELY on completion — retention is display-only.
    COMPLETED_RETENTION_S = 2.5

    def __init__(self, log_path, baseline_tok_s=350, max_lanes=8):
        self.log_path = log_path
        self.baseline_tok_s = baseline_tok_s  # Dynamic baseline from Splash metrics
        self.max_lanes = max_lanes  # Maximum concurrent lanes (from Splash config)
        self.lock = threading.Lock()
        self.active_lanes = {}  # lane_id -> {start_time, estimated_tokens, tok_s, slot}
        self.recent_completed = []  # Last 10 completed requests with tok/s
        self.slot_assignments = {}  # slot -> request_id (tracks which request is in which slot)
        
    def _assign_slot(self, req_id):
        """Assign a request to the first available lane slot (1-max_lanes). Returns slot number or None."""
        used_slots = set(self.slot_assignments.keys())
        for slot in range(1, self.max_lanes + 1):
            if slot not in used_slots:
                self.slot_assignments[slot] = req_id
                return slot
        return None  # All slots full
    
    def _free_slot(self, req_id):
        """Free the slot occupied by a request."""
        slots_to_free = [slot for slot, rid in self.slot_assignments.items() if rid == req_id]
        for slot in slots_to_free:
            del self.slot_assignments[slot]
    
    def parse_log_line(self, line):
        """Parse a single log line and update lane state."""
        # Started line: "Started · request 445 · input 376,870 · cached 376,800 · ..."
        started_match = re.search(r'Started · request (\d+)', line)
        if started_match:
            req_id = int(started_match.group(1))
            with self.lock:
                slot = self._assign_slot(req_id)
                self.active_lanes[req_id] = {
                    'id': req_id,
                    'slot': slot,  # Lane position (1-8) or None if full
                    'start_time': time.time(),
                    'estimated_tokens': 0,
                    'tok_s': 0,
                }
            return
        
        # Terminal line (Done or Cancelled — same shape):
        # "Done · request 445 · input 376,870 · cached 376,800 · output 137 · TTFT 0.1s · 239.4 tok/s · 4.1 tok/cycle"
        # "Cancelled · request 251 · input 86,120 · cached 86,048 · output 47 · tools 20·3673a775 · TTFT 0.0s · 182.2 tok/s · 2.5 tok/cycle"
        # NOTE: output counts >= 1000 are comma-formatted ("output 2,048") — the
        # capture must accept commas or those Done lines silently fail to match
        # and the lane sticks as "decoding" until the 30s stale net fires.
        done_match = re.search(
            r'(?:Done|Cancelled) · request (\d+) ·.*?output ([\d,]+) ·.*?([\d.]+) tok/s',
            line
        )
        if done_match:
            req_id = int(done_match.group(1))
            output_tokens = int(done_match.group(2).replace(',', ''))
            actual_tok_s = float(done_match.group(3))
            cancelled = 'Cancelled' in line
            
            with self.lock:
                if req_id in self.active_lanes:
                    self.active_lanes[req_id]['status'] = 'completed'
                    self.active_lanes[req_id]['completed_at'] = time.time()
                    # Free the slot IMMEDIATELY: the request is terminal, so its
                    # KV slot is released. The old behavior kept the slot assigned
                    # during the display retention, which blocked new requests
                    # from picking it up — under back-to-back load they piled up
                    # with slot=None and the lane count exceeded max_lanes.
                    self._free_slot(req_id)
                
                # Add to recent completed
                self.recent_completed.append({
                    'id': req_id,
                    'output_tokens': output_tokens,
                    'tok_s': actual_tok_s,
                    'cancelled': cancelled,
                    'completed_at': time.time(),
                })
                if len(self.recent_completed) > 10:
                    self.recent_completed = self.recent_completed[-10:]
            return
        
        # TTFT line: "TTFT of request 445: 85.3999 ms: ..."
        ttft_match = re.search(r'TTFT of request (\d+): ([\d.]+) ms', line)
        if ttft_match:
            req_id = int(ttft_match.group(1))
            ttft_ms = float(ttft_match.group(2))
            
            with self.lock:
                if req_id in self.active_lanes:
                    self.active_lanes[req_id]['decode_start'] = time.time() - (ttft_ms / 1000)
            return
    
    def get_active_lanes(self):
        """Return current lane assignments with estimated progress."""
        with self.lock:
            now = time.time()
            result = []
            
            # Remove completed lanes after the short display retention
            # (their slot was already freed when the terminal log line arrived)
            completed_ids = [req_id for req_id, lane in self.active_lanes.items()
                           if lane.get('status') == 'completed' 
                           and now - lane.get('completed_at', now) > self.COMPLETED_RETENTION_S]
            for req_id in completed_ids:
                self._free_slot(req_id)  # idempotent safety
                del self.active_lanes[req_id]
            
            # Safety net: clean up stale lanes (older than 30 seconds) whose
            # terminal line was missed (log rotation, parse mismatch, etc.)
            stale_threshold = 30
            stale_ids = [req_id for req_id, lane in self.active_lanes.items() 
                        if lane.get('status') != 'completed'
                        and now - lane['start_time'] > stale_threshold]
            for req_id in stale_ids:
                self._free_slot(req_id)
                del self.active_lanes[req_id]
            
            for req_id, lane in self.active_lanes.items():
                elapsed = now - lane['start_time']
                
                if 'decode_start' in lane:
                    decode_elapsed = now - lane['decode_start']
                    estimated_tokens = int(decode_elapsed * self.baseline_tok_s)
                else:
                    estimated_tokens = int(elapsed * 100)
                
                estimated_tok_s = self.baseline_tok_s if estimated_tokens > 0 else 0
                
                result.append({
                    'id': req_id,
                    'slot': lane.get('slot'),  # Lane position (1-8)
                    'elapsed_s': elapsed,
                    'estimated_tokens': estimated_tokens,
                    'estimated_tok_s': estimated_tok_s,
                    'status': lane.get('status', 'decoding' if 'decode_start' in lane else 'prefilling'),
                })
            
            # Sort by slot number (None slots last)
            return sorted(result, key=lambda x: (x['slot'] is None, x['slot'] or 0))
    
    def get_recent_completed(self, limit=10):
        """Get recently completed requests with actual tok/s."""
        with self.lock:
            return self.recent_completed[-limit:]
    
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

def get_lane_tracker():
    global _tracker
    if _tracker is None:
        import os
        log_path = os.path.expanduser("~/.omlx/staging/splash-prod-serve.log")
        _tracker = LaneTracker(log_path)
        
        # Start tailing in background
        thread = threading.Thread(target=_tracker.tail_log, daemon=True)
        thread.start()
    
    return _tracker