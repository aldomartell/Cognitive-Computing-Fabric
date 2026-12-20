"""Credential-free demo of actual memory and checkpointed report components."""
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parent/'app'))
from jarvis_memory import MemoryStore
from jarvis_mission_batches import BatchMissionStore

def main():
    with tempfile.TemporaryDirectory(prefix='jarvis-demo-') as folder:
        root=Path(folder)
        memory=MemoryStore(root/'memory.sqlite3')
        memory.add('The demo project uses Python.',approved=True)
        print('Approved local memory:',memory.search('Python')[0]['text'])
        source=root/'example.txt';source.write_text('A small engineering example.\nCheckpointed reports survive process restarts.\n',encoding='utf-8')
        path=root/'missions.sqlite3'
        store=BatchMissionStore(path,[root]);mission=store.create(str(source))
        store.step(mission['id'])
        resumed=BatchMissionStore(path,[root])
        for _ in range(10):
            status=resumed.get(mission['id'])
            if status['status']=='completed':break
            resumed.step(mission['id'])
        status=resumed.get(mission['id'],include_report=True)
        if status['status']!='completed':raise RuntimeError('Demo mission did not complete')
        print('Persistent report:',status['status'])
        print('This demo used temporary synthetic data, real SQLite components and no AI/network/device integrations.')
if __name__=='__main__':main()
