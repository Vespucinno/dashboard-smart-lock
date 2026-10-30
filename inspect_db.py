import sqlite3
c = sqlite3.connect('access_logs.db')
print("TABLES:", c.execute("SELECT name, sql FROM sqlite_master WHERE type='table'").fetchall())
print("LOGS SAMPLE:", c.execute("SELECT * FROM access_logs LIMIT 5").fetchall())
