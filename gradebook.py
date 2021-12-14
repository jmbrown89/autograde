import sys
import click
import pandas as pd
import yaml
from pathlib import Path
import matplotlib.pyplot as plt
import matplotlib.image as mpimg
import time
from pygments import highlight
from pygments.lexers import PythonLexer
from pygments.formatters import ImageFormatter
import subprocess as sp


class Submission:

    def __init__(self, sub_dir, ext="*.py"):

        self.sub_dir = Path(sub_dir)
        parts = str(sub_dir.stem).split("_")
        self.name = " ".join(parts[:-1])
        self.id = parts[-1]
        self.files = sorted((sub_dir / "code").glob(ext))
	
    def __repr__(self):

        return f"{self.name} ({self.id})"

    def run(self):

        for file in self.files:
            
            self._file_to_img(file)
            txt1 = input("Enter preliminary rubric comments:\n")


            if input("Safe to run? (y/n) ") == "y":
                while True:
                    try:
                        sp.call(('python', file))  # TODO custom subprocess
                    finally:
                        if input("Run again? (y/n) ") != "y":
                            break

            txt2 = input("Enter post-execution rubric comments:\n")

    def _file_to_img(self, filename):

        with open(self.sub_dir / filename, 'r') as pf:

            code = pf.read()
            formatter = ImageFormatter(font_name="Liberation Mono", font_size=20)
            img_file = (self.sub_dir / Path(filename).stem).with_suffix('.png')

            with open(img_file, "wb") as f:
                f.write(highlight(code, PythonLexer(), formatter))


class Gradebook:

    def __init__(self, csv_file, yaml_file):

        self.csv_file = csv_file
        self.yaml_file = yaml_file
        self.gb = pd.read_csv(csv_file)
        self.gb["Student ID"] = self.gb["Student ID"].astype(str)
        self.gb = self.gb.set_index("Student ID")
        self.rubric = yaml.safe_load(open(yaml_file, "r"))

        self.

    def show(self, rows=10):

        print(self.gb.head(rows))


@click.command(help="Please specify the folder of renamed submissions and gradebook file as a CSV")
@click.argument('submissions_dir', type=click.Path(exists=True))
@click.argument('gradebook', type=click.Path(exists=True))
@click.argument('rubric', type=click.Path(exists=True))
def run(submissions_dir, gradebook, rubric):

    # Create gradebook
    gb = Gradebook(gradebook, rubric)
    # gb.show()

    for sub_dir in Path(submissions_dir).glob("*/"):

        sub = Submission(sub_dir)
        print(sub)
        sub.run()
        break


if __name__ == "__main__":

    run()

