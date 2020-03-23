import click
from pathlib import Path
from glob import glob
from shutil import copy
from zipfile import ZipFile
from tqdm import tqdm
KEYS = ["Name", "Date Submitted", "Filename"]


@click.command(help="Please specify two folders; one containing zipped submissions and text files, and an output folder.")
@click.argument('submission_dir', type=click.Path(exists=True))
@click.argument('marking_dir', type=click.Path(exists=False))
def rename_all(submission_dir, marking_dir):

    # Prepare directories 
    submission_dir = Path(submission_dir)
    marking_dir = Path(marking_dir)
    marking_dir.mkdir(exist_ok=True, parents=False)

    # Find all txt files
    txt_files = glob(str(Path(submission_dir) / "*.txt"))
    errors = []

    print(f"Unzipping and renaming {len(txt_files)} submissions")

    # Parse txt files to find the submission data
    for text_file in tqdm(txt_files):

        student_data = parse_txt_file(text_file)
        zip_path = submission_dir / student_data["Filename"]
        renamed_dir = marking_dir / student_data["Name"]
        code_dir = renamed_dir / "code"
        code_dir.mkdir(parents=True, exist_ok=True)

        try:
            with ZipFile(zip_path, 'r') as fh:
                fh.extractall(code_dir)
        except Exception as e:
            with open(renamed_dir / "errors.txt", "w") as err:
                err.write(str(e))
            errors.append(student_data["Name"])
        finally:
            copy(text_file, (renamed_dir /student_data["Name"]).with_suffix(".txt"))

    print(f"All valid submissions unzipped to '{marking_dir}'")
    if errors:
        print("The following submissions were invalid (see error.txt for details)")
        print("\n".join(errors))

def parse_txt_file(txt_f):

    # Load data into a tuple of tuples, convert to dictionary
    with open(txt_f, "r") as f: 
        student_data = ((line.strip().split(": ")) for line in f.readlines())
        student_data = {tup[0]: tup[1] for tup in student_data if tup[0] in KEYS}

    # Get rid of spaces
    student_data["Name"] = student_data["Name"].replace(" ", "_")
    return student_data

if __name__ == "__main__":

    rename_all()