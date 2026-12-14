"""Presentation helpers. Catalog positions and original template references stay stable."""
import re
from collections import defaultdict
from .source_data import catalog_line

CODE = r"(?:[A-Za-z]{0,4}\d{3,}[A-Za-z]*|[A-Za-z]{1,4}-\d+|\d{1,2}(?=[.-]\d))(?:(?:[.-]\d+)[A-Za-z]*)*"

def split_name(value):
    marked = re.fullmatch(r"\s*(?:\[([\w.-]+)\]|#?(\d{1,2}[A-Za-z]?)\s+[-–—:|])\s*[-–—:|]?\s*(.+)",value,re.S)
    if marked and any(ch.isdigit() for ch in (marked[1] or marked[2])):
        return marked[1] or marked[2],marked[3].strip()
    match = re.fullmatch(rf"\s*#?({CODE})(?:\s*[-–—:|·]\s*|\.\s+|\s+)(.+)", value, re.S)
    if match and not re.match(r'^(?:mm|ml|ft|lbs?|watt|volt|amp|sq\.? ft|x\s*\d)\b',match[2],re.I):
        return match[1],match[2].strip()
    return "",value

def natural(value):
    return tuple((0,int(s)) if s.isdigit() else (1,s.casefold()) for s in re.split(r'(\d+)',value))

def picker(rows):
    result=[]
    for i,r in enumerate(rows):
        line=catalog_line(i,r)
        line["number"],line["description"]=split_name(r[0])
        line["context"]=" · ".join(dict.fromkeys(r[7:10]))
        result.append(line)
    return sorted(result,key=lambda x:natural(x["description"]))

def catalog_view(rows,args):
    groups=defaultdict(list)
    types=set()
    found=[]
    categories=set()
    subs=set()
    words=re.findall(r'\w+',args.get("q","").casefold())
    for i,r in enumerate(rows):
        number,desc=split_name(r[0])
        accounting=r[4].strip()
        if r[3]:
            types.add(r[3])
        for key,value in (("item",number),("account",accounting)):
            groups[key,value].append((" · ".join(dict.fromkeys([*r[7:10],desc])),i))
        category,sub=r[7:9] if len(r)>9 else ("","")
        if category:
            categories.add(category)
        if args.get("category") and args["category"]!=category:
            continue
        if sub:
            subs.add(sub)
        if args.get("sub") and args["sub"]!=sub:
            continue
        if args.get("type") and args["type"]!=r[3]:
            continue
        if any(args.get(key) and args[key]!=(value or "_") for key,value in (("item",number),("account",accounting))):
            continue
        text=" ".join([*r,desc]).casefold()
        if all(w in text for w in words):
            rank=0 if words and desc.casefold()==" ".join(words) else 1 if all(w in desc.casefold() for w in words) else 2
            found.append((i,number,desc,r,rank))
    by_code=args.get("sort")=="code"
    found.sort(key=lambda x:((not x[1],natural(x[1])) if by_code else (x[4],),natural(x[2])))
    page=max(1,min(args.get("page",1,type=int),max(1,(len(found)+49)//50)))
    codes=sorted(groups.items(),key=lambda x:(x[0][0]!="item",not x[0][1],natural(x[0][1])))
    return dict(categories=sorted(categories),subs=sorted(subs),results=found[(page-1)*50:page*50],count=len(found),page=page,codes=codes,types=sorted(types))
