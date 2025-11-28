import os
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import sqlite3
from datetime import datetime
import queue
import re
import psutil  # For disk space analysis

class FileSearchEngine:
    def __init__(self):
        self.index_db = "file_search_index.db"
        self.is_indexing = False
        self.search_thread = None
        self.stop_search = False
        self.init_database()
    
    def init_database(self):
        """Initialize SQLite database for file indexing"""
        conn = sqlite3.connect(self.index_db)
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS file_index (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT UNIQUE,
                filename TEXT,
                size INTEGER,
                modified_time REAL,
                created_time REAL,
                extension TEXT,
                indexed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_filename ON file_index(filename)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_extension ON file_index(extension)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_path ON file_index(path)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_size ON file_index(size)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_modified ON file_index(modified_time)')
        conn.commit()
        conn.close()

class AdvancedFileFilter:
    @staticmethod
    def get_size_filter_function(min_size, max_size, size_unit):
        """Create a size-based filter function"""
        # Convert to bytes
        multiplier = {
            'B': 1,
            'KB': 1024,
            'MB': 1024**2,
            'GB': 1024**3,
            'TB': 1024**4
        }.get(size_unit, 1)
        
        min_bytes = min_size * multiplier if min_size else 0
        max_bytes = max_size * multiplier if max_size else float('inf')
        
        def size_filter(file_path, file_size):
            return min_bytes <= file_size <= max_bytes
        
        return size_filter
    
    @staticmethod
    def get_date_filter_function(start_date, end_date, date_type):
        """Create a date-based filter function"""
        def date_filter(file_path, file_size, file_mtime, file_ctime):
            if date_type == "modified":
                target_time = file_mtime
            else:  # created
                target_time = file_ctime
            
            target_date = datetime.fromtimestamp(target_time).date()
            
            start_ok = not start_date or target_date >= start_date
            end_ok = not end_date or target_date <= end_date
            
            return start_ok and end_ok
        
        return date_filter
    
    @staticmethod
    def get_duplicate_filter_function(match_by='size'):
        """Create a duplicate file finder function"""
        seen_files = {}
        
        def duplicate_filter(file_path, file_size, file_mtime, file_ctime, filename):
            if match_by == 'size':
                key = file_size
            elif match_by == 'name':
                key = filename.lower()
            elif match_by == 'size_name':
                key = f"{file_size}_{filename.lower()}"
            else:  # content_hash - simplified version using size + mtime
                key = f"{file_size}_{file_mtime}"
            
            if key in seen_files:
                seen_files[key].append(file_path)
                return True
            else:
                seen_files[key] = [file_path]
                return False
        
        return duplicate_filter
    
    @staticmethod
    def get_empty_files_filter_function():
        """Filter for empty files"""
        def empty_filter(file_path, file_size):
            return file_size == 0
        return empty_filter
    
    @staticmethod
    def get_large_files_filter_function(threshold, unit):
        """Filter for files larger than threshold"""
        multiplier = {
            'B': 1,
            'KB': 1024,
            'MB': 1024**2,
            'GB': 1024**3,
            'TB': 1024**4
        }.get(unit, 1024**2)  # Default to MB
        
        threshold_bytes = threshold * multiplier
        
        def large_files_filter(file_path, file_size):
            return file_size >= threshold_bytes
        
        return large_files_filter

class FileSearchApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Advanced File Search - 500GB+ Optimized")
        self.root.geometry("1200x800")
        
        self.search_engine = FileSearchEngine()
        self.advanced_filter = AdvancedFileFilter()
        self.current_search_id = 0
        self.search_queue = queue.Queue()
        
        # Common file extensions organized by category
        self.file_types = {
            "All Files": "*",
            "Documents": [".doc", ".docx", ".pdf", ".txt", ".rtf", ".odt", ".xlsx", ".xls", ".ppt", ".pptx"],
            "Spreadsheets": [".xlsx", ".xls", ".csv", ".ods", ".xlsm", ".xlsb"],
            "Presentations": [".ppt", ".pptx", ".odp", ".key"],
            "Images": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tiff", ".svg", ".webp"],
            "Videos": [".mp4", ".avi", ".mov", ".wmv", ".flv", ".mkv", ".webm"],
            "Audio": [".mp3", ".wav", ".flac", ".aac", ".ogg", ".wma"],
            "Archives": [".zip", ".rar", ".7z", ".tar", ".gz", ".iso"],
            "Code": [".py", ".java", ".cpp", ".c", ".html", ".css", ".js", ".php", ".rb", ".go"],
            "Executables": [".exe", ".msi", ".dmg", ".app", ".deb", ".rpm"]
        }
        
        # Advanced filter variables
        self.advanced_filters = {
            "size_filter": None,
            "date_filter": None,
            "duplicate_filter": None,
            "empty_files_filter": None,
            "large_files_filter": None
        }
        
        self.setup_ui()
        self.setup_bindings()
        
    def setup_ui(self):
        """Setup the user interface"""
        # Create notebook for tabs
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # Basic Search Tab
        basic_tab = ttk.Frame(notebook)
        notebook.add(basic_tab, text="Basic Search")
        
        # Advanced Search Tab
        advanced_tab = ttk.Frame(notebook)
        notebook.add(advanced_tab, text="Advanced Filters")
        
        self.setup_basic_search_tab(basic_tab)
        self.setup_advanced_search_tab(advanced_tab)
        
    def setup_basic_search_tab(self, parent):
        """Setup basic search tab"""
        # Main frame
        main_frame = ttk.Frame(parent, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Configure grid weights
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        main_frame.columnconfigure(1, weight=1)
        main_frame.rowconfigure(4, weight=1)
        
        # Search configuration frame
        config_frame = ttk.LabelFrame(main_frame, text="Search Configuration", padding="5")
        config_frame.grid(row=0, column=0, columnspan=2, sticky=(tk.W, tk.E), pady=(0, 10))
        config_frame.columnconfigure(1, weight=1)
        
        # Search pattern
        ttk.Label(config_frame, text="Search Pattern:").grid(row=0, column=0, sticky=tk.W, padx=(0, 5))
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(config_frame, textvariable=self.search_var, width=40)
        self.search_entry.grid(row=0, column=1, sticky=(tk.W, tk.E), padx=(0, 10))
        
        # Search type
        ttk.Label(config_frame, text="Search Type:").grid(row=0, column=2, sticky=tk.W, padx=(0, 5))
        self.search_type = tk.StringVar(value="filename")
        ttk.Radiobutton(config_frame, text="Filename", variable=self.search_type, value="filename").grid(row=0, column=3, padx=(0, 5))
        ttk.Radiobutton(config_frame, text="Regex", variable=self.search_type, value="regex").grid(row=0, column=4, padx=(0, 10))
        
        # Search directory
        ttk.Label(config_frame, text="Search Directory:").grid(row=1, column=0, sticky=tk.W, padx=(0, 5), pady=(10, 0))
        self.dir_var = tk.StringVar(value=os.path.expanduser("~"))
        self.dir_entry = ttk.Entry(config_frame, textvariable=self.dir_var, width=40)
        self.dir_entry.grid(row=1, column=1, sticky=(tk.W, tk.E), padx=(0, 10), pady=(10, 0))
        ttk.Button(config_frame, text="Browse", command=self.browse_directory).grid(row=1, column=2, pady=(10, 0))
        
        # File type filter
        ttk.Label(config_frame, text="File Type:").grid(row=2, column=0, sticky=tk.W, padx=(0, 5), pady=(10, 0))
        
        # File type selection frame
        filetype_frame = ttk.Frame(config_frame)
        filetype_frame.grid(row=2, column=1, columnspan=4, sticky=(tk.W, tk.E), pady=(10, 0))
        filetype_frame.columnconfigure(0, weight=1)
        
        self.file_type_var = tk.StringVar(value="All Files")
        self.file_type_combo = ttk.Combobox(filetype_frame, textvariable=self.file_type_var, 
                                           values=list(self.file_types.keys()), width=20)
        self.file_type_combo.grid(row=0, column=0, sticky=tk.W)
        self.file_type_combo.bind('<<ComboboxSelected>>', self.on_file_type_selected)
        
        # Custom extension entry
        ttk.Label(filetype_frame, text="Custom Ext:").grid(row=0, column=1, padx=(10, 5))
        self.custom_ext_var = tk.StringVar()
        self.custom_ext_entry = ttk.Entry(filetype_frame, textvariable=self.custom_ext_var, width=15)
        self.custom_ext_entry.grid(row=0, column=2, padx=(0, 10))
        self.custom_ext_entry.bind('<KeyRelease>', self.on_custom_ext_changed)
        
        # Options frame
        options_frame = ttk.Frame(config_frame)
        options_frame.grid(row=3, column=0, columnspan=5, sticky=(tk.W, tk.E), pady=(10, 0))
        
        # Case sensitivity
        self.case_sensitive = tk.BooleanVar()
        ttk.Checkbutton(options_frame, text="Case Sensitive", variable=self.case_sensitive).grid(row=0, column=0, padx=(0, 10))
        
        # Use indexing
        self.use_index = tk.BooleanVar(value=True)
        ttk.Checkbutton(options_frame, text="Use Index (Faster for repeated searches)", variable=self.use_index).grid(row=0, column=1, padx=(0, 10))
        
        # Exact extension match
        self.exact_extension = tk.BooleanVar(value=True)
        ttk.Checkbutton(options_frame, text="Exact Extension Match", variable=self.exact_extension).grid(row=0, column=2, padx=(0, 10))
        
        # Max results
        ttk.Label(options_frame, text="Max Results:").grid(row=0, column=3, padx=(10, 5))
        self.max_results = tk.StringVar(value="1000")
        ttk.Spinbox(options_frame, from_=100, to=10000, increment=100, textvariable=self.max_results, width=8).grid(row=0, column=4)
        
        # Control buttons
        control_frame = ttk.Frame(main_frame)
        control_frame.grid(row=1, column=0, columnspan=2, sticky=(tk.W, tk.E), pady=(0, 10))
        
        self.search_button = ttk.Button(control_frame, text="Start Search", command=self.start_search)
        self.search_button.grid(row=0, column=0, padx=(0, 10))
        
        self.stop_button = ttk.Button(control_frame, text="Stop Search", command=self.stop_search, state=tk.DISABLED)
        self.stop_button.grid(row=0, column=1, padx=(0, 10))
        
        ttk.Button(control_frame, text="Build Index", command=self.build_index).grid(row=0, column=2, padx=(0, 10))
        ttk.Button(control_frame, text="Clear Index", command=self.clear_index).grid(row=0, column=3, padx=(0, 10))
        
        # Quick filter buttons for common searches
        quick_filter_frame = ttk.LabelFrame(main_frame, text="Quick Filters", padding="5")
        quick_filter_frame.grid(row=2, column=0, columnspan=2, sticky=(tk.W, tk.E), pady=(0, 10))
        
        ttk.Button(quick_filter_frame, text="Large Files (>100MB)", 
                  command=lambda: self.apply_large_files_filter(100, 'MB')).grid(row=0, column=0, padx=(0, 5))
        ttk.Button(quick_filter_frame, text="Empty Files", 
                  command=self.apply_empty_files_filter).grid(row=0, column=1, padx=(0, 5))
        ttk.Button(quick_filter_frame, text="Recent Files (Last 7 days)", 
                  command=lambda: self.apply_recent_files_filter(7)).grid(row=0, column=2, padx=(0, 5))
        ttk.Button(quick_filter_frame, text="Duplicate Files", 
                  command=lambda: self.apply_duplicate_filter('size')).grid(row=0, column=3, padx=(0, 5))
        
        # Current filter display
        self.filter_display_frame = ttk.Frame(main_frame)
        self.filter_display_frame.grid(row=3, column=0, columnspan=2, sticky=(tk.W, tk.E), pady=(0, 5))
        
        self.filter_label = ttk.Label(self.filter_display_frame, text="Filter: All Files", foreground="blue")
        self.filter_label.grid(row=0, column=0, sticky=tk.W)
        
        # Progress frame
        self.progress_frame = ttk.Frame(main_frame)
        self.progress_frame.grid(row=4, column=0, columnspan=2, sticky=(tk.W, tk.E), pady=(0, 10))
        
        self.progress_label = ttk.Label(self.progress_frame, text="Ready")
        self.progress_label.grid(row=0, column=0, sticky=tk.W)
        
        self.progress = ttk.Progressbar(self.progress_frame, mode='indeterminate')
        self.progress.grid(row=1, column=0, sticky=(tk.W, tk.E), pady=(5, 0))
        self.progress_frame.columnconfigure(0, weight=1)
        
        # Results frame
        results_frame = ttk.LabelFrame(main_frame, text="Search Results", padding="5")
        results_frame.grid(row=5, column=0, columnspan=2, sticky=(tk.W, tk.E, tk.N, tk.S))
        results_frame.columnconfigure(0, weight=1)
        results_frame.rowconfigure(0, weight=1)
        
        # Results treeview
        columns = ("filename", "path", "size", "modified", "extension")
        self.results_tree = ttk.Treeview(results_frame, columns=columns, show="headings")
        
        # Configure columns
        self.results_tree.heading("filename", text="Filename")
        self.results_tree.heading("path", text="Path")
        self.results_tree.heading("size", text="Size")
        self.results_tree.heading("modified", text="Modified")
        self.results_tree.heading("extension", text="Extension")
        
        self.results_tree.column("filename", width=200)
        self.results_tree.column("path", width=350)
        self.results_tree.column("size", width=80)
        self.results_tree.column("modified", width=120)
        self.results_tree.column("extension", width=80)
        
        # Scrollbar for results
        scrollbar = ttk.Scrollbar(results_frame, orient=tk.VERTICAL, command=self.results_tree.yview)
        self.results_tree.configure(yscrollcommand=scrollbar.set)
        
        self.results_tree.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        scrollbar.grid(row=0, column=1, sticky=(tk.N, tk.S))
        
        # Status bar
        self.status_var = tk.StringVar(value="Ready")
        status_bar = ttk.Label(main_frame, textvariable=self.status_var, relief=tk.SUNKEN)
        status_bar.grid(row=6, column=0, columnspan=2, sticky=(tk.W, tk.E), pady=(10, 0))
        
        # Bind double-click to open file
        self.results_tree.bind("<Double-1>", self.on_double_click)
        
        # Update filter display
        self.update_filter_display()
        
    def setup_advanced_search_tab(self, parent):
        """Setup advanced search tab with advanced filtering options"""
        main_frame = ttk.Frame(parent, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Size filter frame
        size_frame = ttk.LabelFrame(main_frame, text="File Size Filter", padding="5")
        size_frame.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(size_frame, text="Min Size:").grid(row=0, column=0, padx=(0, 5))
        self.min_size_var = tk.StringVar()
        min_size_entry = ttk.Entry(size_frame, textvariable=self.min_size_var, width=10)
        min_size_entry.grid(row=0, column=1, padx=(0, 10))
        
        ttk.Label(size_frame, text="Max Size:").grid(row=0, column=2, padx=(0, 5))
        self.max_size_var = tk.StringVar()
        max_size_entry = ttk.Entry(size_frame, textvariable=self.max_size_var, width=10)
        max_size_entry.grid(row=0, column=3, padx=(0, 10))
        
        self.size_unit_var = tk.StringVar(value="MB")
        size_unit_combo = ttk.Combobox(size_frame, textvariable=self.size_unit_var, 
                                      values=["B", "KB", "MB", "GB", "TB"], width=5)
        size_unit_combo.grid(row=0, column=4, padx=(0, 10))
        
        ttk.Button(size_frame, text="Apply Size Filter", 
                  command=self.apply_size_filter).grid(row=0, column=5)
        
        # Date filter frame
        date_frame = ttk.LabelFrame(main_frame, text="Date Filter", padding="5")
        date_frame.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(date_frame, text="Start Date (YYYY-MM-DD):").grid(row=0, column=0, padx=(0, 5))
        self.start_date_var = tk.StringVar()
        start_date_entry = ttk.Entry(date_frame, textvariable=self.start_date_var, width=12)
        start_date_entry.grid(row=0, column=1, padx=(0, 10))
        
        ttk.Label(date_frame, text="End Date (YYYY-MM-DD):").grid(row=0, column=2, padx=(0, 5))
        self.end_date_var = tk.StringVar()
        end_date_entry = ttk.Entry(date_frame, textvariable=self.end_date_var, width=12)
        end_date_entry.grid(row=0, column=3, padx=(0, 10))
        
        self.date_type_var = tk.StringVar(value="modified")
        ttk.Radiobutton(date_frame, text="Modified Date", variable=self.date_type_var, value="modified").grid(row=0, column=4, padx=(0, 5))
        ttk.Radiobutton(date_frame, text="Created Date", variable=self.date_type_var, value="created").grid(row=0, column=5, padx=(0, 10))
        
        ttk.Button(date_frame, text="Apply Date Filter", 
                  command=self.apply_date_filter).grid(row=0, column=6)
        
        # Duplicate files frame
        duplicate_frame = ttk.LabelFrame(main_frame, text="Duplicate Files Finder", padding="5")
        duplicate_frame.pack(fill=tk.X, pady=(0, 10))
        
        self.duplicate_match_var = tk.StringVar(value="size")
        ttk.Radiobutton(duplicate_frame, text="Match by Size", 
                       variable=self.duplicate_match_var, value="size").grid(row=0, column=0, padx=(0, 10))
        ttk.Radiobutton(duplicate_frame, text="Match by Name", 
                       variable=self.duplicate_match_var, value="name").grid(row=0, column=1, padx=(0, 10))
        ttk.Radiobutton(duplicate_frame, text="Match by Size+Name", 
                       variable=self.duplicate_match_var, value="size_name").grid(row=0, column=2, padx=(0, 10))
        
        ttk.Button(duplicate_frame, text="Find Duplicates", 
                  command=self.apply_duplicate_filter).grid(row=0, column=3, padx=(0, 10))
        
        # Large files finder frame
        large_files_frame = ttk.LabelFrame(main_frame, text="Large Files Finder", padding="5")
        large_files_frame.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(large_files_frame, text="Find files larger than:").grid(row=0, column=0, padx=(0, 5))
        self.large_files_threshold_var = tk.StringVar(value="100")
        threshold_entry = ttk.Entry(large_files_frame, textvariable=self.large_files_threshold_var, width=8)
        threshold_entry.grid(row=0, column=1, padx=(0, 5))
        
        self.large_files_unit_var = tk.StringVar(value="MB")
        large_unit_combo = ttk.Combobox(large_files_frame, textvariable=self.large_files_unit_var, 
                                       values=["KB", "MB", "GB", "TB"], width=4)
        large_unit_combo.grid(row=0, column=2, padx=(0, 10))
        
        ttk.Button(large_files_frame, text="Find Large Files", 
                  command=self.apply_large_files_filter_custom).grid(row=0, column=3, padx=(0, 10))
        
        # Disk space analysis frame
        disk_frame = ttk.LabelFrame(main_frame, text="Disk Space Analysis", padding="5")
        disk_frame.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Button(disk_frame, text="Analyze Disk Usage by Folder", 
                  command=self.analyze_disk_usage).grid(row=0, column=0, padx=(0, 10))
        ttk.Button(disk_frame, text="Find Largest Folders", 
                  command=self.find_largest_folders).grid(row=0, column=1, padx=(0, 10))
        
        # Clear filters frame
        clear_frame = ttk.Frame(main_frame)
        clear_frame.pack(fill=tk.X, pady=(10, 0))
        
        ttk.Button(clear_frame, text="Clear All Filters", 
                  command=self.clear_all_filters, style="Accent.TButton").grid(row=0, column=0)
        
        # Advanced results frame (for disk analysis, etc.)
        self.advanced_results_frame = ttk.LabelFrame(main_frame, text="Advanced Results", padding="5")
        self.advanced_results_frame.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        
        self.advanced_results_text = tk.Text(self.advanced_results_frame, height=15, wrap=tk.WORD)
        scrollbar = ttk.Scrollbar(self.advanced_results_frame, orient=tk.VERTICAL, command=self.advanced_results_text.yview)
        self.advanced_results_text.configure(yscrollcommand=scrollbar.set)
        
        self.advanced_results_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
    
    def setup_bindings(self):
        """Setup keyboard bindings"""
        self.root.bind('<Return>', lambda event: self.start_search())
        self.root.bind('<Escape>', lambda event: self.stop_search())
    
    def browse_directory(self):
        """Browse for directory"""
        directory = filedialog.askdirectory(initialdir=self.dir_var.get())
        if directory:
            self.dir_var.set(directory)
    
    def on_file_type_selected(self, event):
        """Handle file type selection"""
        self.custom_ext_var.set("")  # Clear custom extension when preset is selected
        self.update_filter_display()
    
    def on_custom_ext_changed(self, event):
        """Handle custom extension input"""
        if self.custom_ext_var.get().strip():
            self.file_type_var.set("")  # Clear preset when custom extension is entered
        self.update_filter_display()
    
    def update_filter_display(self):
        """Update the filter display label"""
        selected_type = self.file_type_var.get()
        custom_ext = self.custom_ext_var.get().strip()
        
        if custom_ext:
            extensions = [ext.strip() for ext in custom_ext.split(',')]
            display_text = f"Filter: {', '.join(extensions)}"
        elif selected_type in self.file_types:
            if selected_type == "All Files":
                display_text = "Filter: All Files"
            else:
                extensions = self.file_types[selected_type]
                display_text = f"Filter: {selected_type} ({', '.join(extensions)})"
        else:
            display_text = "Filter: All Files"
        
        self.filter_label.config(text=display_text)
    
    def get_selected_extensions(self):
        """Get the list of selected extensions for filtering"""
        selected_type = self.file_type_var.get()
        custom_ext = self.custom_ext_var.get().strip()
        
        if custom_ext:
            # Parse custom extensions (comma-separated)
            extensions = [ext.strip().lower() for ext in custom_ext.split(',')]
            # Ensure extensions start with dot
            extensions = [ext if ext.startswith('.') else f'.{ext}' for ext in extensions if ext]
            return extensions
        elif selected_type in self.file_types:
            if selected_type == "All Files":
                return []  # Empty list means no filtering
            else:
                return self.file_types[selected_type]
        else:
            return []  # No filtering
    
    def build_index(self):
        """Build file index for faster searches"""
        directory = self.dir_var.get()
        if not directory or not os.path.exists(directory):
            messagebox.showerror("Error", "Please select a valid directory")
            return
        
        def index_files():
            self.search_engine.is_indexing = True
            self.update_status("Building index...")
            self.progress.start()
            
            try:
                conn = sqlite3.connect(self.search_engine.index_db)
                cursor = conn.cursor()
                
                # Clear existing index for this directory
                cursor.execute("DELETE FROM file_index WHERE path LIKE ?", (f"{directory}%",))
                
                file_count = 0
                batch_size = 1000
                batch_data = []
                
                for root, dirs, files in os.walk(directory):
                    if self.search_engine.stop_search:
                        break
                    
                    for file in files:
                        try:
                            full_path = os.path.join(root, file)
                            stat = os.stat(full_path)
                            
                            batch_data.append((
                                full_path,
                                file,
                                stat.st_size,
                                stat.st_mtime,
                                stat.st_ctime,
                                os.path.splitext(file)[1].lower()
                            ))
                            
                            file_count += 1
                            
                            if len(batch_data) >= batch_size:
                                cursor.executemany('''
                                    INSERT OR REPLACE INTO file_index 
                                    (path, filename, size, modified_time, created_time, extension)
                                    VALUES (?, ?, ?, ?, ?, ?)
                                ''', batch_data)
                                conn.commit()
                                batch_data = []
                                
                                self.update_status(f"Indexed {file_count} files...")
                        
                        except (OSError, PermissionError):
                            continue
                
                # Insert remaining batch
                if batch_data:
                    cursor.executemany('''
                        INSERT OR REPLACE INTO file_index 
                        (path, filename, size, modified_time, created_time, extension)
                        VALUES (?, ?, ?, ?, ?, ?)
                    ''', batch_data)
                    conn.commit()
                
                conn.close()
                self.update_status(f"Indexing complete. {file_count} files indexed.")
                
            except Exception as e:
                self.update_status(f"Indexing error: {str(e)}")
            finally:
                self.search_engine.is_indexing = False
                self.progress.stop()
        
        threading.Thread(target=index_files, daemon=True).start()
    
    def clear_index(self):
        """Clear the file index"""
        if messagebox.askyesno("Confirm", "Clear all indexed files?"):
            try:
                conn = sqlite3.connect(self.search_engine.index_db)
                cursor = conn.cursor()
                cursor.execute("DELETE FROM file_index")
                conn.commit()
                conn.close()
                self.update_status("Index cleared")
            except Exception as e:
                messagebox.showerror("Error", f"Failed to clear index: {str(e)}")
    
    def start_search(self):
        """Start file search"""
        if self.search_engine.is_indexing:
            messagebox.showwarning("Warning", "Please wait for indexing to complete")
            return
        
        pattern = self.search_var.get().strip()
        if not pattern:
            messagebox.showwarning("Warning", "Please enter a search pattern")
            return
        
        directory = self.dir_var.get()
        if not directory or not os.path.exists(directory):
            messagebox.showerror("Error", "Please select a valid directory")
            return
        
        # Clear previous results
        for item in self.results_tree.get_children():
            self.results_tree.delete(item)
        
        self.search_button.config(state=tk.DISABLED)
        self.stop_button.config(state=tk.NORMAL)
        self.progress.start()
        self.search_engine.stop_search = False
        self.current_search_id += 1
        
        # Start search in separate thread
        self.search_thread = threading.Thread(
            target=self.perform_search, 
            args=(pattern, directory, self.current_search_id),
            daemon=True
        )
        self.search_thread.start()
        
        # Start processing results from queue
        self.process_search_results()
    
    def perform_search(self, pattern, directory, search_id):
        """Perform the actual file search"""
        try:
            start_time = time.time()
            results_found = 0
            max_results = int(self.max_results.get())
            extensions = self.get_selected_extensions()
            
            if self.use_index.get() and os.path.exists(self.search_engine.index_db):
                results_found = self.search_with_index(pattern, directory, search_id, max_results, extensions)
            else:
                results_found = self.search_filesystem(pattern, directory, search_id, max_results, extensions)
            
            search_time = time.time() - start_time
            self.search_queue.put(("status", f"Search complete. Found {results_found} files in {search_time:.2f} seconds"))
            
        except Exception as e:
            self.search_queue.put(("status", f"Search error: {str(e)}"))
        finally:
            self.search_queue.put(("finished", None))
    
    def search_with_index(self, pattern, directory, search_id, max_results, extensions):
        """Search using the file index"""
        conn = sqlite3.connect(self.search_engine.index_db)
        cursor = conn.cursor()
        
        search_type = self.search_type.get()
        case_sensitive = self.case_sensitive.get()
        
        # Build the base query
        query_parts = ["SELECT path, filename, size, modified_time, extension FROM file_index WHERE"]
        params = []
        
        # Add filename pattern matching
        if search_type == "filename":
            if case_sensitive:
                query_parts.append("filename LIKE ?")
                params.append(f"%{pattern}%")
            else:
                query_parts.append("filename LIKE ? COLLATE NOCASE")
                params.append(f"%{pattern}%")
        else:  # regex - using LIKE as fallback
            query_parts.append("filename LIKE ?")
            params.append(f"%{pattern}%")
        
        # Add directory filter
        query_parts.append("AND path LIKE ?")
        params.append(f"{directory}%")
        
        # Add extension filter if specified
        if extensions:
            placeholders = ','.join(['?'] * len(extensions))
            query_parts.append(f"AND extension IN ({placeholders})")
            params.extend(extensions)
        
        # Add limit
        query_parts.append("LIMIT ?")
        params.append(max_results)
        
        query = " ".join(query_parts)
        cursor.execute(query, params)
        results = cursor.fetchall()
        
        for path, filename, size, modified, extension in results:
            if search_id != self.current_search_id or self.search_engine.stop_search:
                break
            
            self.search_queue.put(("result", (path, filename, size, modified, extension)))
        
        conn.close()
        return len(results)
    
    def search_filesystem(self, pattern, directory, search_id, max_results, extensions):
        """Search filesystem directly"""
        search_type = self.search_type.get()
        case_sensitive = self.case_sensitive.get()
        results_found = 0
        
        def matches_pattern(filename, pattern):
            if search_type == "filename":
                if case_sensitive:
                    return pattern in filename
                else:
                    return pattern.lower() in filename.lower()
            else:  # regex
                try:
                    flags = 0 if case_sensitive else re.IGNORECASE
                    return re.search(pattern, filename, flags) is not None
                except re.error:
                    return pattern in filename  # Fallback to simple search
        
        def matches_extension(filename, extensions):
            if not extensions:
                return True  # No extension filter
            
            file_ext = os.path.splitext(filename)[1].lower()
            if self.exact_extension.get():
                return file_ext in extensions
            else:
                return any(file_ext.endswith(ext) for ext in extensions)
        
        # Use ThreadPoolExecutor for parallel directory traversal
        with ThreadPoolExecutor(max_workers=min(32, (os.cpu_count() or 1) * 4)) as executor:
            future_to_path = {}
            
            for root, dirs, files in os.walk(directory):
                if search_id != self.current_search_id or self.search_engine.stop_search:
                    break
                
                # Submit batch of files for checking
                for file in files:
                    if results_found >= max_results:
                        break
                    
                    # Quick extension filter before submitting to thread
                    if not matches_extension(file, extensions):
                        continue
                    
                    future = executor.submit(self.check_file, root, file, pattern, search_type, case_sensitive, extensions)
                    future_to_path[future] = (root, file)
            
            # Process completed futures
            for future in as_completed(future_to_path):
                if search_id != self.current_search_id or self.search_engine.stop_search:
                    break
                
                root, file = future_to_path[future]
                try:
                    result = future.result()
                    if result:
                        path, filename, size, modified, extension = result
                        self.search_queue.put(("result", (path, filename, size, modified, extension)))
                        results_found += 1
                        
                        if results_found % 100 == 0:
                            self.search_queue.put(("status", f"Found {results_found} files..."))
                        
                        if results_found >= max_results:
                            break
                except Exception:
                    continue
        
        return results_found
    
    def check_file(self, root, file, pattern, search_type, case_sensitive, extensions):
        """Check if a file matches the search pattern and extension"""
        try:
            full_path = os.path.join(root, file)
            
            # Check extension first (faster)
            if extensions:
                file_ext = os.path.splitext(file)[1].lower()
                if self.exact_extension.get():
                    if file_ext not in extensions:
                        return None
                else:
                    if not any(file_ext.endswith(ext) for ext in extensions):
                        return None
            
            # Check filename pattern
            if search_type == "filename":
                if case_sensitive:
                    match = pattern in file
                else:
                    match = pattern.lower() in file.lower()
            else:  # regex
                try:
                    flags = 0 if case_sensitive else re.IGNORECASE
                    match = re.search(pattern, file, flags) is not None
                except re.error:
                    match = pattern in file  # Fallback to simple search
            
            if match:
                stat = os.stat(full_path)
                file_ext = os.path.splitext(file)[1].lower()
                return (full_path, file, stat.st_size, stat.st_mtime, file_ext)
        
        except (OSError, PermissionError):
            pass
        
        return None
    
    def process_search_results(self):
        """Process results from the search queue"""
        try:
            while True:
                try:
                    msg_type, data = self.search_queue.get_nowait()
                    
                    if msg_type == "result":
                        path, filename, size, modified, extension = data
                        modified_str = datetime.fromtimestamp(modified).strftime("%Y-%m-%d %H:%M:%S")
                        size_str = self.format_size(size)
                        
                        self.results_tree.insert("", tk.END, values=(filename, path, size_str, modified_str, extension))
                    
                    elif msg_type == "status":
                        self.update_status(data)
                    
                    elif msg_type == "finished":
                        self.search_finished()
                        break
                
                except queue.Empty:
                    # Schedule next check
                    self.root.after(100, self.process_search_results)
                    break
        
        except Exception as e:
            self.update_status(f"Error processing results: {str(e)}")
            self.search_finished()
    
    def search_finished(self):
        """Clean up after search completion"""
        self.search_button.config(state=tk.NORMAL)
        self.stop_button.config(state=tk.DISABLED)
        self.progress.stop()
        self.search_engine.stop_search = False
    
    def stop_search(self):
        """Stop the current search"""
        self.search_engine.stop_search = True
        self.update_status("Search stopped by user")
        self.search_finished()
    
    def update_status(self, message):
        """Update status bar"""
        self.status_var.set(message)
        self.progress_label.config(text=message)
    
    def format_size(self, size_bytes):
        """Format file size in human readable format"""
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if size_bytes < 1024.0:
                return f"{size_bytes:.1f} {unit}"
            size_bytes /= 1024.0
        return f"{size_bytes:.1f} PB"
    
    def on_double_click(self, event):
        """Open file on double click"""
        selection = self.results_tree.selection()
        if selection:
            item = selection[0]
            values = self.results_tree.item(item, 'values')
            if values:
                file_path = values[1]  # path is in second column
                try:
                    if os.name == 'nt':  # Windows
                        os.startfile(file_path)
                    elif os.name == 'posix':  # Linux, macOS
                        os.system(f'xdg-open "{file_path}"' if os.uname().sysname != 'Darwin' else f'open "{file_path}"')
                except Exception as e:
                    messagebox.showerror("Error", f"Cannot open file: {str(e)}")

    # NEW ADVANCED FILTERING METHODS

    def apply_size_filter(self):
        """Apply file size filter"""
        try:
            min_size = float(self.min_size_var.get()) if self.min_size_var.get() else None
            max_size = float(self.max_size_var.get()) if self.max_size_var.get() else None
            unit = self.size_unit_var.get()
            
            if min_size is None and max_size is None:
                messagebox.showwarning("Warning", "Please enter at least one size limit")
                return
            
            self.advanced_filters["size_filter"] = self.advanced_filter.get_size_filter_function(
                min_size, max_size, unit
            )
            self.update_status(f"Size filter applied: {min_size or 0}-{max_size or '∞'} {unit}")
            self.start_advanced_search()
            
        except ValueError:
            messagebox.showerror("Error", "Please enter valid numbers for size limits")
    
    def apply_date_filter(self):
        """Apply date filter"""
        try:
            start_date_str = self.start_date_var.get()
            end_date_str = self.end_date_var.get()
            date_type = self.date_type_var.get()
            
            start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date() if start_date_str else None
            end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date() if end_date_str else None
            
            if not start_date and not end_date:
                messagebox.showwarning("Warning", "Please enter at least one date")
                return
            
            self.advanced_filters["date_filter"] = self.advanced_filter.get_date_filter_function(
                start_date, end_date, date_type
            )
            
            start_text = start_date.strftime("%Y-%m-%d") if start_date else "∞"
            end_text = end_date.strftime("%Y-%m-%d") if end_date else "now"
            self.update_status(f"Date filter applied: {start_text} to {end_text} ({date_type})")
            self.start_advanced_search()
            
        except ValueError:
            messagebox.showerror("Error", "Please enter dates in YYYY-MM-DD format")
    
    def apply_duplicate_filter(self, match_by=None):
        """Apply duplicate file filter"""
        match_by = match_by or self.duplicate_match_var.get()
        self.advanced_filters["duplicate_filter"] = self.advanced_filter.get_duplicate_filter_function(match_by)
        self.update_status(f"Duplicate filter applied (match by: {match_by})")
        self.start_advanced_search()
    
    def apply_empty_files_filter(self):
        """Apply empty files filter"""
        self.advanced_filters["empty_files_filter"] = self.advanced_filter.get_empty_files_filter_function()
        self.update_status("Empty files filter applied")
        self.start_advanced_search()
    
    def apply_large_files_filter(self, threshold, unit):
        """Apply large files filter with preset values"""
        self.large_files_threshold_var.set(str(threshold))
        self.large_files_unit_var.set(unit)
        self.apply_large_files_filter_custom()
    
    def apply_large_files_filter_custom(self):
        """Apply large files filter with custom values"""
        try:
            threshold = float(self.large_files_threshold_var.get())
            unit = self.large_files_unit_var.get()
            
            self.advanced_filters["large_files_filter"] = self.advanced_filter.get_large_files_filter_function(
                threshold, unit
            )
            self.update_status(f"Large files filter applied: >{threshold} {unit}")
            self.start_advanced_search()
            
        except ValueError:
            messagebox.showerror("Error", "Please enter a valid number for threshold")
    
    def apply_recent_files_filter(self, days):
        """Apply recent files filter"""
        end_date = datetime.now().date()
        start_date = end_date - timedelta(days=days)
        
        self.start_date_var.set(start_date.strftime("%Y-%m-%d"))
        self.end_date_var.set(end_date.strftime("%Y-%m-%d"))
        self.date_type_var.set("modified")
        
        self.apply_date_filter()
    
    def clear_all_filters(self):
        """Clear all advanced filters"""
        for key in self.advanced_filters:
            self.advanced_filters[key] = None
        
        # Clear input fields
        self.min_size_var.set("")
        self.max_size_var.set("")
        self.start_date_var.set("")
        self.end_date_var.set("")
        self.large_files_threshold_var.set("100")
        
        self.update_status("All filters cleared")
    
    def start_advanced_search(self):
        """Start search using advanced filters"""
        directory = self.dir_var.get()
        if not directory or not os.path.exists(directory):
            messagebox.showerror("Error", "Please select a valid directory")
            return
        
        # Clear previous results
        for item in self.results_tree.get_children():
            self.results_tree.delete(item)
        
        self.search_button.config(state=tk.DISABLED)
        self.stop_button.config(state=tk.NORMAL)
        self.progress.start()
        self.search_engine.stop_search = False
        self.current_search_id += 1
        
        # Start search in separate thread
        self.search_thread = threading.Thread(
            target=self.perform_advanced_search, 
            args=(directory, self.current_search_id),
            daemon=True
        )
        self.search_thread.start()
        
        # Start processing results from queue
        self.process_search_results()
    
    def perform_advanced_search(self, directory, search_id):
        """Perform search using advanced filters"""
        try:
            start_time = time.time()
            results_found = 0
            max_results = int(self.max_results.get())
            
            # Check if any advanced filters are active
            active_filters = [f for f in self.advanced_filters.values() if f is not None]
            if not active_filters:
                self.search_queue.put(("status", "No active filters. Please configure filters first."))
                return 0
            
            if self.use_index.get() and os.path.exists(self.search_engine.index_db):
                results_found = self.advanced_search_with_index(directory, search_id, max_results, active_filters)
            else:
                results_found = self.advanced_search_filesystem(directory, search_id, max_results, active_filters)
            
            search_time = time.time() - start_time
            self.search_queue.put(("status", f"Advanced search complete. Found {results_found} files in {search_time:.2f} seconds"))
            
        except Exception as e:
            self.search_queue.put(("status", f"Search error: {str(e)}"))
        finally:
            self.search_queue.put(("finished", None))
    
    def advanced_search_with_index(self, directory, search_id, max_results, active_filters):
        """Advanced search using the file index"""
        conn = sqlite3.connect(self.search_engine.index_db)
        cursor = conn.cursor()
        
        # Build base query
        query = "SELECT path, filename, size, modified_time, created_time, extension FROM file_index WHERE path LIKE ?"
        params = [f"{directory}%"]
        
        cursor.execute(query, params)
        results = cursor.fetchall()
        
        filtered_count = 0
        for path, filename, size, modified_time, created_time, extension in results:
            if search_id != self.current_search_id or self.search_engine.stop_search or filtered_count >= max_results:
                break
            
            # Apply all active filters
            matches_all = True
            for filter_func in active_filters:
                try:
                    # Different filters require different parameters
                    if filter_func == self.advanced_filters["size_filter"]:
                        if not filter_func(path, size):
                            matches_all = False
                            break
                    elif filter_func == self.advanced_filters["date_filter"]:
                        if not filter_func(path, size, modified_time, created_time):
                            matches_all = False
                            break
                    elif filter_func == self.advanced_filters["duplicate_filter"]:
                        if not filter_func(path, size, modified_time, created_time, filename):
                            matches_all = False
                            break
                    elif filter_func == self.advanced_filters["empty_files_filter"]:
                        if not filter_func(path, size):
                            matches_all = False
                            break
                    elif filter_func == self.advanced_filters["large_files_filter"]:
                        if not filter_func(path, size):
                            matches_all = False
                            break
                except Exception:
                    matches_all = False
                    break
            
            if matches_all:
                self.search_queue.put(("result", (path, filename, size, modified_time, extension)))
                filtered_count += 1
        
        conn.close()
        return filtered_count
    
    def advanced_search_filesystem(self, directory, search_id, max_results, active_filters):
        """Advanced search by scanning filesystem"""
        results_found = 0
        
        def check_file_advanced(root, file):
            """Check if a file matches all active filters"""
            try:
                full_path = os.path.join(root, file)
                stat = os.stat(full_path)
                file_ext = os.path.splitext(file)[1].lower()
                
                # Apply all active filters
                matches_all = True
                for filter_func in active_filters:
                    try:
                        # Different filters require different parameters
                        if filter_func == self.advanced_filters["size_filter"]:
                            if not filter_func(full_path, stat.st_size):
                                matches_all = False
                                break
                        elif filter_func == self.advanced_filters["date_filter"]:
                            if not filter_func(full_path, stat.st_size, stat.st_mtime, stat.st_ctime):
                                matches_all = False
                                break
                        elif filter_func == self.advanced_filters["duplicate_filter"]:
                            if not filter_func(full_path, stat.st_size, stat.st_mtime, stat.st_ctime, file):
                                matches_all = False
                                break
                        elif filter_func == self.advanced_filters["empty_files_filter"]:
                            if not filter_func(full_path, stat.st_size):
                                matches_all = False
                                break
                        elif filter_func == self.advanced_filters["large_files_filter"]:
                            if not filter_func(full_path, stat.st_size):
                                matches_all = False
                                break
                    except Exception:
                        matches_all = False
                        break
                
                if matches_all:
                    return (full_path, file, stat.st_size, stat.st_mtime, file_ext)
            
            except (OSError, PermissionError):
                pass
            
            return None
        
        # Use ThreadPoolExecutor for parallel directory traversal
        with ThreadPoolExecutor(max_workers=min(32, (os.cpu_count() or 1) * 4)) as executor:
            future_to_path = {}
            
            for root, dirs, files in os.walk(directory):
                if search_id != self.current_search_id or self.search_engine.stop_search:
                    break
                
                if results_found >= max_results:
                    break
                
                # Submit files for checking
                for file in files:
                    if results_found >= max_results:
                        break
                    
                    future = executor.submit(check_file_advanced, root, file)
                    future_to_path[future] = (root, file)
            
            # Process completed futures
            for future in as_completed(future_to_path):
                if search_id != self.current_search_id or self.search_engine.stop_search:
                    break
                
                if results_found >= max_results:
                    break
                
                try:
                    result = future.result()
                    if result:
                        path, filename, size, modified, extension = result
                        self.search_queue.put(("result", (path, filename, size, modified, extension)))
                        results_found += 1
                        
                        if results_found % 100 == 0:
                            self.search_queue.put(("status", f"Found {results_found} files..."))
                except Exception:
                    continue
        
        return results_found
    
    def analyze_disk_usage(self):
        """Analyze disk usage by folder"""
        directory = self.dir_var.get()
        if not directory or not os.path.exists(directory):
            messagebox.showerror("Error", "Please select a valid directory")
            return
        
        def analyze():
            self.update_status("Analyzing disk usage...")
            self.progress.start()
            
            try:
                folder_sizes = {}
                
                for root, dirs, files in os.walk(directory):
                    if self.search_engine.stop_search:
                        break
                    
                    total_size = 0
                    for file in files:
                        try:
                            file_path = os.path.join(root, file)
                            total_size += os.path.getsize(file_path)
                        except (OSError, PermissionError):
                            continue
                    
                    folder_sizes[root] = total_size
                
                # Sort by size
                sorted_folders = sorted(folder_sizes.items(), key=lambda x: x[1], reverse=True)
                
                # Display results
                self.advanced_results_text.delete(1.0, tk.END)
                self.advanced_results_text.insert(tk.END, "Disk Usage Analysis by Folder:\n\n")
                
                for folder, size in sorted_folders[:50]:  # Top 50
                    size_str = self.format_size(size)
                    self.advanced_results_text.insert(tk.END, f"{size_str:>12} - {folder}\n")
                
                self.update_status("Disk usage analysis complete")
                
            except Exception as e:
                self.update_status(f"Analysis error: {str(e)}")
            finally:
                self.progress.stop()
        
        threading.Thread(target=analyze, daemon=True).start()
    
    def find_largest_folders(self):
        """Find largest folders (similar to disk usage but focused on immediate subfolders)"""
        directory = self.dir_var.get()
        if not directory or not os.path.exists(directory):
            messagebox.showerror("Error", "Please select a valid directory")
            return
        
        def find_largest():
            self.update_status("Finding largest folders...")
            self.progress.start()
            
            try:
                folder_sizes = {}
                
                # Get immediate subdirectories
                for item in os.listdir(directory):
                    item_path = os.path.join(directory, item)
                    if os.path.isdir(item_path):
                        total_size = 0
                        for root, dirs, files in os.walk(item_path):
                            if self.search_engine.stop_search:
                                break
                            for file in files:
                                try:
                                    file_path = os.path.join(root, file)
                                    total_size += os.path.getsize(file_path)
                                except (OSError, PermissionError):
                                    continue
                        folder_sizes[item] = total_size
                
                # Sort by size
                sorted_folders = sorted(folder_sizes.items(), key=lambda x: x[1], reverse=True)
                
                # Display results
                self.advanced_results_text.delete(1.0, tk.END)
                self.advanced_results_text.insert(tk.END, f"Largest Folders in {directory}:\n\n")
                
                for folder, size in sorted_folders:
                    size_str = self.format_size(size)
                    self.advanced_results_text.insert(tk.END, f"{size_str:>12} - {folder}\n")
                
                self.update_status("Largest folders analysis complete")
                
            except Exception as e:
                self.update_status(f"Analysis error: {str(e)}")
            finally:
                self.progress.stop()
        
        threading.Thread(target=find_largest, daemon=True).start()

def main():
    root = tk.Tk()
    app = FileSearchApp(root)
    root.mainloop()

if __name__ == "__main__":
    main()