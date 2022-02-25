import sys
import click
from pathlib import Path
from glob import glob
from shutil import copy, rmtree
from zipfile import ZipFile, BadZipFile
from tqdm import tqdm
import time
from collections import defaultdict
import warnings

KEYS = ["Name", "Date Submitted", "Filename"]


def rename_all(submission_zip, reports_dir, out_dir="renamed", cleanup=True):

    print("autograde | renaming Blackboard submissions...")
    time.sleep(1)

    # Prepare directories 
    submission_zip = Path(submission_zip)
    submission_dir = (submission_zip.parent / submission_zip.name).with_suffix('')

    if submission_dir.is_dir():
        print(f"Already unzipped to '{submission_dir}'. Skipping...")
    else:
        try:
            with ZipFile(submission_zip, 'r') as bulk:
                bulk.extractall(submission_dir)
        except BadZipFile as e:
            print("Unable to extract bulk submission - zip invalid. Terminating.")
            return

    # Create marking directory
    marking_dir = Path(submission_zip.parent / out_dir)
    marking_dir.mkdir(exist_ok=True, parents=False)

    # Find all txt files
    txt_files = glob(str(Path(submission_dir) / "*.txt"))
    errors = set()

    # Find reports, if applicable
    reports = []
    if reports_dir:
        reports_dir = Path(reports_dir)
        reports = list(reports_dir.glob("*.*"))

    print(f"Unzipping and renaming {len(txt_files)} submissions")

    # Parse txt files to find the submission data
    for text_file in tqdm(txt_files):

        # Parse student data from txt file
        student_data = parse_txt_file(text_file)

        # Make code dirs
        renamed_dir = marking_dir / student_data["Name"]
        code_dir = renamed_dir / "code"
        code_dir.mkdir(parents=True, exist_ok=True)

        # Loop through zip files
        for file in student_data["Filename"]:

            zip_path = submission_dir / file

            try:
                with ZipFile(zip_path, 'r') as fh:
                    fh.extractall(code_dir)
            except Exception as e:
                with open(renamed_dir / "errors.txt", "a+") as err:
                    err.write(f"{str(e)}: {str(zip_path.name)}\n")
                errors.add(student_data["Name"])
            finally:
                copy(text_file, (renamed_dir / student_data["Name"]).with_suffix(".txt"))

        # Retrieve report
        if reports:
            fname, lname = student_data["Name"].split("_")[0:-1]

            candidates = []
            for r in reports:

                if r.suffix.lower() != ".pdf": continue

                try:
                    id, report_title = r.name.split(" - ")[:2]
                    parts = report_title.split(" ")
                    first_name, last_name = parts[0], parts[1]

                    if fname.lower() == first_name.lower() and lname.lower() == last_name.lower():
                        candidates.append(r)
                except IndexError:
                    continue

            if len(candidates) != 1:
                with open(renamed_dir / "errors.txt", "a+") as err:
                    err.write(f"No unique report found for '{fname} {lname}' (double-check Blackboard)")
                errors.add(student_data["Name"])
                continue

            copy(candidates[0], renamed_dir)


    print(f"All valid submissions unzipped to '{marking_dir}'")
    if errors:
        print("The following submissions were invalid (see errors.txt for details)")
        print("\n".join(errors))

    if cleanup:
        rmtree(submission_dir)


def parse_txt_file(txt_f):

    txt_f = Path(txt_f)
    student_data = defaultdict(list)
    # Load data into a tuple of tuples, convert to dictionary
    with open(txt_f, "r") as f: 

        student_data['id'] = txt_f.name.split("_")[1]
        student_tuples = list((line.strip().split(": ")) for line in f.readlines())

        for tup in student_tuples:
            
            try:
                k, v = tup
                if k not in KEYS:
                    continue
                else:
                    student_data[k].append(v)

                if k != "Filename":
                    student_data[k] = student_data[k][0]

            except ValueError:
                pass

    # Get rid of spaces
    student_data["Name"] = student_data["Name"].replace(" ", "_")
    return student_data


if __name__ == "__main__":

    import sys
    rename_all(sys.argv[1], sys.argv[2])
