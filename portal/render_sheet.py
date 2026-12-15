"""Bounded, isolated rasterization of a single drawing page."""
import io
import ctypes
import json
import sys
import resource
from PIL import Image, ImageOps

def render(raw,page):
    anchors=[]
    boxes=[]
    count=1
    Image.MAX_IMAGE_PIXELS=40_000_000
    if raw.startswith(b'%PDF-'):
        import pypdfium2 as pdf
        with pdf.PdfDocument(raw) as doc:
            count=len(doc)
            if not 1<=page<=count:raise IndexError(count)
            sheet=doc[page-1]
            w,h=sheet.get_size()
            scale=3600/max(w,h)
            bitmap=sheet.render(scale=scale)
            image=bitmap.to_pil().convert('RGB')
            if not sheet.get_rotation():
                left,bottom,_,_=sheet.get_bbox()
                seen=set()
                count_points=0
                for obj in sheet.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_PATH],max_depth=1):
                    n=pdf.raw.FPDFPath_CountSegments(obj)
                    count_points+=n
                    if count_points>45000:break
                    matrix=obj.get_matrix()
                    vertices=[]
                    for idx in range(n):
                        segment=pdf.raw.FPDFPath_GetPathSegment(obj,idx)
                        x,y=ctypes.c_float(),ctypes.c_float()
                        if not pdf.raw.FPDFPathSegment_GetPoint(segment,x,y):continue
                        a,b=matrix.on_point(x.value,y.value)
                        point=(round((a-left)*scale),round((h-b+bottom)*scale))
                        if 0<=point[0]<=image.width and 0<=point[1]<=image.height:
                            seen.add(point)
                            vertices.append(point)
                    if len(vertices)==5 and vertices[0]==vertices[-1] and len(set(vertices))==4:
                        xs,ys=map(set,zip(*vertices))
                        if len(xs)==len(ys)==2 and min(max(xs)-min(xs),max(ys)-min(ys))>50 and len(boxes)<600:
                            boxes.append([min(xs),min(ys),max(xs),max(ys)])
                anchors=sorted(seen)[:6000]
    else:
        if page!=1:raise IndexError(1)
        original=Image.open(io.BytesIO(raw),formats=['PNG','JPEG','WEBP'])
        if original.width*original.height>40_000_000: raise ValueError()
        original.thumbnail((3600,3600))
        original=ImageOps.exif_transpose(original).convert('RGBA')
        image=Image.new('RGB',original.size,'white')
        image.paste(original,mask=original.getchannel('A'))
    if min(image.size)<32: raise ValueError()
    out=io.BytesIO()
    image.save(out,'JPEG',quality=94)
    return dict(width=image.width,height=image.height,pages=count,anchors=anchors,boxes=boxes),out.getvalue()

if __name__=='__main__':
    resource.setrlimit(resource.RLIMIT_CPU,(12,14))
    resource.setrlimit(resource.RLIMIT_AS,(1100*1024**2,1100*1024**2))
    try:
        meta,content=render(sys.stdin.buffer.read(),int(sys.argv[1]))
        sys.stdout.buffer.write(json.dumps(meta).encode()+b'\n'+content)
    except IndexError as exc:
        print('Page not available. Page count: '+str(exc),file=sys.stderr)
        sys.exit(2)
