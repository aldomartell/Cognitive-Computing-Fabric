"""Play the existing intro in its own process; never share PortAudio with JARVIS."""
import sys

def play(path):
    import sounddevice as sd
    import numpy as np
    from pydub import AudioSegment
    clip=AudioSegment.from_mp3(path)
    samples=np.array(clip.get_array_of_samples()).astype(np.float32)/(2**15)
    samples=samples.reshape((-1,clip.channels))
    output=None
    try:
        output=sd.OutputStream(samplerate=clip.frame_rate,channels=clip.channels,dtype='float32',latency=.06)
        output.start();step=max(1,int(clip.frame_rate*.04))
        for offset in range(0,len(samples),step):output.write(samples[offset:offset+step])
        output.stop()
    finally:
        if output is not None:output.close()

if __name__=='__main__':
    try:
        if len(sys.argv)!=2:raise ValueError('Expected intro path')
        play(sys.argv[1])
    except Exception:raise SystemExit(2)
