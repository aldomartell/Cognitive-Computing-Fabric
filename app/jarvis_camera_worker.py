"""Single default-camera capture in a disposable helper process; no GUI/network."""
import os
from pathlib import Path
import sys

MAX_BYTES=1024*1024


def capture_bytes(cv):
    cap=None
    try:
        cap=cv.VideoCapture(0,cv.CAP_DSHOW if os.name=='nt' else cv.CAP_ANY)
        if not cap.isOpened():raise ValueError('Default camera unavailable.')
        cap.set(cv.CAP_PROP_FRAME_WIDTH,1280);cap.set(cv.CAP_PROP_FRAME_HEIGHT,720)
        frame=None
        for _ in range(5):
            ok,candidate=cap.read()
            if ok and candidate is not None:frame=candidate
        if frame is None:raise ValueError('No camera frame.')
        height,width=frame.shape[:2]
        if height<=0 or width<=0 or height*width>16000000:raise ValueError('Invalid camera frame dimensions.')
        scale=min(1.,1280/max(height,width))
        if scale<1:frame=cv.resize(frame,(max(1,int(width*scale)),max(1,int(height*scale))),interpolation=cv.INTER_AREA)
        ok,encoded=cv.imencode('.jpg',frame,[cv.IMWRITE_JPEG_QUALITY,85])
        if not ok:raise ValueError('Camera image encoding failed.')
        data=encoded.tobytes()
        if not data or len(data)>MAX_BYTES:raise ValueError('Camera JPEG exceeds limit.')
        return data
    finally:
        if cap is not None:cap.release()


def main():
    if len(sys.argv)!=2:return 2
    sys.path.insert(0,str(Path(sys.argv[1]).resolve()))
    try:
        import cv2
        if hasattr(cv2,'setLogLevel'):cv2.setLogLevel(0)
        data=capture_bytes(cv2)
        sys.stdout.buffer.write(data);sys.stdout.buffer.flush()
        return 0
    except Exception:return 2

if __name__=='__main__':raise SystemExit(main())
