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

		return f"{self.name} ({self.id_}) at {self.date} {self.time}\nSubmission: {self.zip_file}"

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
			img_file = (self.tmp_dir / Path(filename).stem).with_suffix('.bmp')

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

	try:
		tmp_dir = Path(sub.unzip())
	except Exception:
		print(sub.zip_file)
		tmp_dir = input("Not a valid zip file! Unzip manually and paste path here.")

	student_data.at[id_, 'Complete'] = True

	# Verify that files have been submitted with correct names
	complete, py_files = sub.validate(tmp_dir)

	if not complete:
		print("Incomplete submission. Files submitted:")
		print('\n'.join(str(x) for x in py_files))
		student_data.at[id_, 'Complete'] = False
		
	# Keep track of per-task marks and feedback
	marks = []
	feedbacks = []

	for t, (name, max_mark) in FILENAMES.items():

		print(f"### Task {t} ###")
		fname = py_files.get(name)

		# Visual check of code for safety/quality
		if fname:
			sub.display_file(fname) 

		# Appears to have been marked already
		if not student_data.loc[id_].isnull()[f'Task {t}']:

			print(f"~~~ {tmp_dir} ~~~")
			print("Mark: " + str(student_data.loc[id_, f'Task {t}']))
			print(student_data.loc[id_, 'Feedback'])

			choice = input(f"Task {t} appears to be marked!\nType 'r' to remark, 's' to skip this student, 'f' for feedback, or 'Enter' to go next task: ")	
			if choice.lower() == 's':
				plt.close()
				return
			elif choice.lower() == 'r':
				pass
			elif choice.lower() == 'f':
				fb = input("Feedback for the student: ")
				feedbacks.append(f'Task {t}: ' + fb)
				plt.close('all')
				continue
			else:
				plt.close('all')
				marks.append(student_data.loc[id_, f'Task {t}'])
				continue

		# Python file with correct name could not be found
		if fname is None:

			print(', '.join([k for k, _ in py_files.items()]))
			key = input("No file with correct name found.\nIf you can see it above, type the key here (or 'Enter' to mark zero.)")
			
			if not key:
				student_data.at[id_, f'Task {t}'] = 0
				continue
			else:
				fname = py_files[key]
				sub.display_file(fname) 

		if input("Is that code safe to import and run? (y/n)").lower() != 'y':
			print("Skipped!")
			student_data.at[id_, f'Task {t}'] = 0
			plt.close()
			continue

		fb = input("Feedback for the student (quality, mistakes, wrong name, etc.): ")
		feedbacks.append(f'Task {t}: ' + fb)

		# Import as a module
		module_name= Path(fname).stem
		full_path = tmp_dir / fname
		spec = importlib.util.spec_from_file_location(f"{module_name}.{module_name}", full_path)
		module = importlib.util.module_from_spec(spec)

		try:
			spec.loader.exec_module(module)
			print("Executing code...")
			time.sleep(0.5)

			result = TASKS[t-1](module)
			if result:
				msg = f"Code works! Input mark (out of {max_mark}) or hit 'Enter' for maximum: "
			else:
				msg = f"Code is incorrect. Input mark (out of {max_mark}): "

		except AttributeError:
			msg = f"Code does not use a function. Input mark (out of {max_mark}): "
		except KeyboardInterrupt:
			msg = f"Quit execution, presumably an infinite loop? Input mark (out of {max_mark}): "
		except Exception as e:
			msg = f"Exception thrown during import/exection. Input mark (out of {max_mark}): "

		mark = int(input(msg) or max_mark)
		marks.append(mark)
		student_data.at[id_, f'Task {t}'] = mark
		plt.close()

	presentation = int(input("Please input marks for overall code presentation (out of 10): "))
	student_data.at[id_, 'Presentation'] = presentation
	task_names = [f"Task {i}" for i in range(1, 7)]

	data_marks = sum(student_data.loc[id_][task_names].values)
	print(data_marks)
	total = int(data_marks) + presentation
	print(f"Student scored {total}/{100} overall.")
	student_data.at[id_, 'Total'] = total

	if feedbacks:
		student_data.at[id_, 'Feedback'] = student_data.at[id_, 'Feedback'] + ' '.join(feedbacks)


def load_csv(xls):

	try:
		student_data = pd.read_csv(xls, encoding="utf-16").set_index('Student ID')
	except UnicodeError:
		student_data = pd.read_csv(xls).set_index('Student ID')

	return student_data

if __name__ == '__main__':

	try:
		zipfile, xls = sys.argv[1:]
	except (IndexError, ValueError) as e:
		print("Usage: python mark_submissions.py <bulk-download.zip> <grade-report.xls>")
		exit(1)

	student_data = load_csv(xls)

	if "Complete" not in student_data.columns: # file hasn't been saved before
		columns = ["Complete"] + [f"Task {i}" for i in range(1, 7)] + ["Presentation", "Feedback", "Total", "Done"]
		student_data = pd.concat([student_data, pd.DataFrame(columns=columns)], axis=1)

	student_data['Feedback'] = student_data['Feedback'].astype(str)

	# Unzip the bulk download and parse
	unzip_dir = Path(Path(zipfile).stem)
	unzip_dir.mkdir(exist_ok=True)

	with ZipFile(zipfile, 'r') as fh:
		fh.extractall(unzip_dir)

	txt_files = unzip_dir.glob('*.txt')
	# print('\n~~~~\n'.join([str(x.stem) + '\n' + str(y.stem) for x, y in file_tuples]))

	submissions = []
	dict_list = []

	for idx, txt_f in enumerate(txt_files):

		with open(txt_f, 'r') as th:

			submitter = th.readlines()
			parts = submitter[0].split()
			name = " ".join(parts[1:-1])
			id_ = parts[-1]
			id_ = int(id_[1:-1])
			date_time = submitter[2].split()[2:7]
			date, time_ = " ".join(date_time[:-1]), date_time[-1]

			zip_f = ' '.join(submitter[-2].split()[1:])
			zip_f = unzip_dir / zip_f

			if not zip_f.exists():
				print(f"Submission for #{id_} not found. Skipping...")
				continue

			sobj = Submission(id_, name, date, time_, zip_f)
			submissions.append(sobj)

			dict_list.append(dict(sid=id_, sname=name.split()[-1], fname=' '.join(name.split()[:-1]),
				txtf=' '.join(submitter[-2].split()[1:]), zipf=zip_f.name))

			# print(sobj)
			# print(student_data.loc[sobj.id_])
			# print(submitter[0])
			# print(submitter[-2])
			# print(zip_f)
			# okay = input('Okay?') == 'y'

			# if not okay:
			# 	incorrect.append(id_)

	# # print(incorrect)
	# df = pd.DataFrame(data=dict_list).sort_values(by='sname')
	# df['different'] = df['txtf'] != df['zipf']
	# df.to_csv('mistakes.csv')
	# exit(0)

	submissions = sorted(submissions, key=lambda x: x.name.split()[-1])

	for sub in submissions:

		print(sub)
		# print(student_data.loc[sub.id_, 'Done'])
		if sub.id_ not in student_data.index or student_data.loc[sub.id_, 'Done'] == True:
			
			print("Already marked.")
			continue

		print('#################')

		try:
			mark_submission(sub, student_data)
			student_data.to_csv(xls, encoding="utf-16")
			print("Data saved.")
			# rmtree(sub.tmp_dir)

		except KeyboardInterrupt:
			print("Marking interrupted!")

			try:
				rmtree(sub.tmp_dir)
			except FileNotFoundError:
				pass

			if input("Quit? (y/n)").lower() == 'y':
				exit(0)

	print("Marking complete!")
