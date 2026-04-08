import sqlite3

db = sqlite3.connect("data.db")
db.execute("UPDATE users SET role='user'")
db.execute("UPDATE users SET role='admin' WHERE lower(email)=?", ("adnan.hasanovicß2@gmail.com",))
db.commit()
print("done")
