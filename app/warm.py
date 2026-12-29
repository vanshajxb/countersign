"""Run once at build time: reads the sample scans so the first live run is quick."""
from . import data, pdfgen, reader
if __name__ == "__main__":
    for s in data.SAMPLES.values():
        reader.open_document(pdfgen.sample(s["id"], s["spec"])); print("ready:", s["title"])
