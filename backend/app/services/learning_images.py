"""按图片容器内容识别类型和尺寸，不信任扩展名/MIME 声明。"""
import struct
import zlib
from app.core.errors import AppError

def inspect_image(data):
    mime=None;w=h=0
    try:
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            offset=8;seen=set()
            while offset+12<=len(data):
                length=struct.unpack(">I",data[offset:offset+4])[0]
                kind=data[offset+4:offset+8];end=offset+12+length
                if end>len(data):raise ValueError()
                chunk=data[offset+8:offset+8+length]
                crc=struct.unpack(">I",data[offset+8+length:end])[0]
                if zlib.crc32(kind+chunk)&0xffffffff!=crc:raise ValueError()
                if kind==b"IHDR":w,h=struct.unpack(">II",chunk[:8])
                seen.add(kind);offset=end
                if kind==b"IEND":break
            if not {b"IHDR",b"IDAT",b"IEND"}<=seen or offset!=len(data):raise ValueError()
            mime="image/png"
        elif data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
            offset=2
            while offset+4<len(data):
                if data[offset]!=255:raise ValueError()
                while data[offset]==255:offset+=1
                marker=data[offset];offset+=1
                if marker in (0xd8,0xd9):continue
                length=struct.unpack(">H",data[offset:offset+2])[0]
                if length<2 or offset+length>len(data):raise ValueError()
                if marker in (0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf):
                    h,w=struct.unpack(">HH",data[offset+3:offset+7]);break
                if marker==0xda:break
                offset+=length
            mime="image/jpeg"
        elif data.startswith(b"RIFF") and data[8:12]==b"WEBP" and len(data)>=30:
            if int.from_bytes(data[4:8],"little")+8!=len(data):raise ValueError()
            kind=data[12:16]
            if kind==b"VP8X":w=1+int.from_bytes(data[24:27],"little");h=1+int.from_bytes(data[27:30],"little")
            elif kind==b"VP8 " and data[23:26]==b"\x9d\x01\x2a":w=int.from_bytes(data[26:28],"little")&0x3fff;h=int.from_bytes(data[28:30],"little")&0x3fff
            elif kind==b"VP8L" and data[20]==0x2f:
                bits=int.from_bytes(data[21:25],"little");w=1+(bits&0x3fff);h=1+((bits>>14)&0x3fff)
            mime="image/webp"
        if not mime or min(w,h)<1 or max(w,h)>8192 or w*h>25_000_000:raise ValueError()
        return mime
    except (ValueError,IndexError,struct.error):
        raise AppError(400,"IMAGE_INVALID","请选择有效的 JPEG、PNG 或 WebP 图片（边长不超过8192像素）")
