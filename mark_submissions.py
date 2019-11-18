#!/usr/bin/env python3
import pandas as pd
from zipfile import ZipFile
import sys
from pathlib import Path
import tempfile
import importlib.util
from shutil import rmtree
import os
import matplotlib.pyplot as plt
import matplotlib.image as mpimg
import time
from pygments import highlight
from pygments.lexers import PythonLexer
from pygments.formatters import ImageFormatter

from tasks import TASKS, FILENAMES


class Submission:

	def __init__(self, id_, name, date, time_, zip_file):

		self.id_ = id_
		self.name = name
		self.date = date
		self.time = time_
		self.zip_file = zip_file

	def __repr__(self):

		return f"{self.name} ({self.id_}) at {self.date} {self.time}"

	def unzip(self):

		tmp_dir = tempfile.mkdtemp()
		with ZipFile(self.zip_file, 'r') as zh:
			zh.extractall(tmp_dir)
		self.tmp_dir = Path(tmp_dir)
		return tmp_dir

	def validate(self, sub_dir):

		py_files = Path(sub_dir).rglob('*.py')
		py_files = {x.name: x for x in py_files}

		filenames = [x[0] for x in FILENAMES.values()] 
		return set(py_files.keys()) == set(filenames), py_files

	def display_file(self, filename):

		with open(self.tmp_dir / filename, 'r') as pf:

			code = pf.read()
			formatter = ImageFormatter(font_name="Liberation Mono", font_size=20)
			img_file = self.tmp_dir / "code.bmp"

			with open(img_file, "wb") as f:
				f.write(highlight(code, PythonLexer(), formatter))

			plt.figure(figsize=(12,6))
			img = mpimg.imread(img_file)
			imgplot = plt.imshow(img)
			plt.title(filename)
			plt.draw()
			plt.pause(0.001)
	

def mark_submission(sub, student_data):

	# Unzip submission 
	print(sub)
	id_ = sub.id_
	tmp_dir = Path(sub.unzip())
	student_data.at[id_, 'Complete'] = True

	# Verify that files have been submitted with correct names
	complete, py_files = sub.validate(tmp_dir)
	if not complete:
		print("Incomplete submission. Files submitted:")
		print('\n'.join(str(x) for x in py_files))
		student_data.at[id_, 'Complete'] = False

	# Keep track of per-task marks and feedback
	marks = []
	feedbacks = ['Feedback']

	for t, (name, max_mark) in FILENAMES.items():

		print(f"### Task {t} ###")
		fname = py_files.get(name)

		# Appears to have been marked already
		if not student_data.loc[id_].isnull()[f'Task {t}']:
			print(student_data.loc[id_])
			skip = input("Already appears to be marked. Skip? (y/n)").lower() == 'y'
			if skip:
				return

		# Python file with correct name could not be found
		if fname is None:
			print("No .py file submitted. Zero marks awarded.")
			student_data.at[id_, f'Task {t}'] = 0
			continue

		sub.display_file(fname)  # visual check of code for safety/quality

		if input("Is that code safe to import and run? (y/n)").lower() != 'y':
			print("Skipped!")
			student_data.at[id_, f'Task {t}'] = 0
			plt.close()
			continue

		module_name= Path(fname).stem
		full_path = tmp_dir / fname
		spec = importlib.util.spec_from_file_location(f"{module_name}.{module_name}", full_path)
		module = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(module) 

		print("Executing code...")
		time.sleep(0.5)

		try:
			result, total = TASKS[t-1](module)
			if result:
				msg = f"Code works! Input mark (out of {max_mark}) or hit 'Enter' for maximum: "
			else:
				msg = f"Code doesn't work. Input mark (out of {max_mark}): "
		except Exception as e:
			print(e)
			total = 0
			msg = f"Exception thrown! Input mark (out of {max_mark}: "

		mark = int(input(msg) or total)
		marks.append(mark)
		student_data.at[id_, f'Task {t}'] = mark
		feedbacks.append(f'Task {t}: {input("Feedback for the student: ")}')
		plt.close()

	presentation = int(input("Please input marks for overall code presentation (out of 10): "))
	student_data.at[id_, 'Presentation'] = presentation
	rmtree(tmp_dir)

	total = sum(marks) + presentation
	print(f"Student scored {total}/{100} overall.")
	student_data.at[id_, 'Total'] = total
	student_data.at[id_, 'Feedback'] = ' '.join(feedbacks)

	check = input("Go to next submission? ('Enter' to continue, or 'n' to re-assess task) ")
	if check == 'n':
		mark_submission(sub, student_data)
	

if __name__ == '__main__':

	try:
		zipfile, xls = sys.argv[1:]
	except (IndexError, ValueError) as e:
		print("Usage: python mark_submissions.py <bulk-download.zip> <grade-report.xls>")
		exit(1)

	# Load the Excel file using Pandas - UTF-16 encoding
	try:
		student_data = pd.read_csv(xls, encoding="utf-16").set_index('Student ID')
	except UnicodeError:
		student_data = pd.read_csv(xls).set_index('Student ID')

	if "Complete" not in student_data.columns: # file hasn't been saved before
		columns = ["Complete"] + [f"Task {i}" for i in range(1, 7)] + ["Presentation", "Feedback", "Total"]
		student_data = pd.concat([student_data, pd.DataFrame(columns=columns)], axis=1)
		student_data['Feedback'] = student_data['Feedback'].astype(str)

	# Unzip the bulk download and parse
	unzip_dir = Path(Path(zipfile).stem)
	unzip_dir.mkdir(exist_ok=True)

	with ZipFile(zipfile, 'r') as fh:
		fh.extractall(unzip_dir)

	txt_files = unzip_dir.glob('*.txt')
	zip_files = unzip_dir.glob('*.zip')

	file_tuples = zip(sorted(txt_files), sorted(zip_files))
	submissions = []

	for txt_f, zip_f in file_tuples:

		with open(txt_f, 'r') as th:

			submitter = th.readlines()
			parts = submitter[0].split()
			name = " ".join(parts[1:-1])
			id_ = parts[-1]
			id_ = int(id_[1:-1])
			date_time = submitter[2].split()[2:7]
			date, time_ = " ".join(date_time[:-1]), date_time[-1]
			sobj = Submission(id_, name, date, time_, zip_f)
			submissions.append(sobj)

	submissions = sorted(submissions, key=lambda x: x.name.split()[-1])
	for sub in submissions:
		
		if sub.id_ not in student_data.index:
			continue
		try:
			mark_submission(sub, student_data)
			student_data.to_csv(xls, encoding="utf-16")
			print("Data saved.")
		except KeyboardError:
			print("Marking interrupted! Clearing temp directory.")
			rmtree(sub.tmp_dir)

			if input("Quit? (y/n)").lower() == 'y':
				exit(0)

	print("Marking complete!")
