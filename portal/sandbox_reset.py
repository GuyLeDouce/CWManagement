"""Reset only the designated sandbox, keeping its membership and configuration."""
from collections import Counter
from flask import abort
from .domain import create_draw_schedule, now, uid
from .records import version
from .rooms import get

TEST_ID_HASH="e39a9b7c87d03f42a679a4c2f277f3133077d39f93693fcaffc66b3ca1d0d07e"
ROLES={"owner","operations","admin"}

def eligible(project):
    return version(project["id"])==TEST_ID_HASH and project["name"].strip().casefold()=="test project"

def inspect(db,p):
    if not eligible(p):
        abort(404)
    pid=p["id"]
    rows=db.all("SELECT * FROM entries WHERE project=? ORDER BY id",(pid,))
    keys=["directory."+k for k in ("rooms."+pid,"holidays."+pid,"sheet."+pid+".design","sheet."+pid+".build","tm."+pid,"coord."+pid,"work."+pid)]
    settings=db.all("SELECT * FROM settings WHERE key IN (?,?,?,?,?,?,?) ORDER BY key",keys)
    return dict(project=p,rows=rows,settings=settings,rooms=len(get(db,pid)["rooms"]),
                counts=dict(Counter(r["kind"] for r in rows)),stamp=version([p,rows,settings]))

def reset(db,pid,author,stamp):
    import json
    db.lock(pid)
    p=db.one("SELECT * FROM projects WHERE id=?",(pid,))
    if not p or not eligible(p):
        abort(404)
    data=inspect(db,p)
    if data["stamp"]!=stamp:
        abort(409,"Project changed. Review the reset again.")
    backup=uid()
    db.run("INSERT INTO sandbox_backups(id,project,created,actor,payload) VALUES(?,?,?,?,?)",
           (backup,pid,now(),author,json.dumps(data)))
    db.run("INSERT INTO sandbox_files(backup,id,filename,mime,content) SELECT ?,a.id,a.filename,a.mime,a.content FROM assets a JOIN entries e ON e.id=a.id WHERE e.project=?",(backup,pid))
    for setting in data["settings"]:
        db.run("DELETE FROM settings WHERE key=?",(setting["key"],))
    db.run("DELETE FROM assets WHERE id IN (SELECT id FROM entries WHERE project=?)",(pid,))
    db.run("DELETE FROM entries WHERE project=?",(pid,))
    db.run("UPDATE projects SET phase='Design',due='',construction_authorized=NULL,authorized_by=NULL WHERE id=?",(pid,))
    create_draw_schedule(db,pid,author)
    result=inspect(db,db.one("SELECT * FROM projects WHERE id=?",(pid,)))
    if result["counts"]!={"schedule":8} or result["settings"] or result["rooms"]:
        raise ValueError("Reset verification failed.")
    return backup
