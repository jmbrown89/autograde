import click
from pathlib import Path
from zipfile import ZipFile, BadZipFile, ZIP_DEFLATED
from shutil import move
from os import remove
from shutil import rmtree
import csv
from tempfile import TemporaryDirectory, mkdtemp
from tqdm import tqdm

from rename_submissions import parse_txt_file

VALID_EXTS = [".cpp", ".h", ".csv", ".txt"]

@click.command(help="Please specify the bulk zip from Blackboard, and the directory where renamed submissions and mapping file should go")
@click.argument('submission_zip', type=click.Path(exists=True))
@click.argument('out_dir', type=click.Path(exists=False))
def codepost(submission_zip, out_dir):

    submission_zip = Path(submission_zip)
    out_dir = Path(out_dir)

    # remove old unzipped dir if it exists
    if out_dir.is_dir():
        rmtree(out_dir)

    out_dir.mkdir(exist_ok=False)

     # unzip all submissions to tmp dir
    tmp_bulk = Path(mkdtemp())
    try: 
        with ZipFile(submission_zip, 'r') as bulk:
            bulk.extractall(str(tmp_bulk))
    except BadZipFile as e:
        print(e)
        return

    # Get submission data from text files
    txt_files = tmp_bulk.glob("*.txt")
    parsed = map(parse_txt_file, txt_files)
    
    mapping = []
    for submission in tqdm(parsed):

        includes_zip = False
        valid_submission = False

        for sub_file in submission["Filename"]:
            
            sub_file = Path(sub_file)
            if sub_file.suffix == ".zip":

                # New zip file to create
                includes_zip = True
                new_dir = out_dir / (sub_file.parent / "_".join(sub_file.name.split("_")[1:4]))
                new_zip = new_dir.with_suffix(".zip")
                new_dir.mkdir()

                #print(sub_file, new_zip)
                move(tmp_bulk / sub_file, new_zip)

                # Unzip to a temp file, flag invalid files
                valid_files = []

                with ZipFile(out_dir / new_zip, 'r') as sub:

                    sub.extractall(new_dir)
                    all_files = list(Path(new_dir).rglob("*.*"))

                    for ext in VALID_EXTS:
                        valid_files.extend(Path(new_dir).rglob("*"+ext))

                    if len(all_files) == len(valid_files):
                        valid_submission = True

                # # Add ID to list
                # id_ = new_file.name.split("_")[0]
                # mapping.append([id_, id_ + "@students.lincoln.ac.uk"])

    rmtree(tmp_bulk)

    # Output mapping file
    with open(out_dir / "mapping.csv", "w", newline='') as f:
        writer = csv.writer(f)
        writer.writerows(mapping)


if __name__ == "__main__":

    codepost()
