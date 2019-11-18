from io import StringIO
import sys
from contextlib import redirect_stdout

FILENAMES = {1: ('str_abba.py', 10),
			 2: ('compare_ages.py', 15),
			 3: ('guessing_game.py', 15),
			 4: ('pig_latin.py', 20),
			 5: ('cal_frequency.py', 15),
			 6: ('no_three_sum.py', 15)}

# TODO fix this code so that only the function is imported
# Adding in a line here to demonstration a pull request
def task1(module):

	returned, output = std_in_out(module.str_abba, "Hi\nAnne")
	return "HiAnneAnneHi" in output


def task2(module):

	expected_output = int(input(
		"What is the expected age difference based on an input of 10?"
	))

	std_in = sys.stdin
	with StringIO() as buf, redirect_stdout(buf):

		f = StringIO('10')
		sys.stdin = f
		module.compare_ages()
		f.close()
		output = buf.getvalue()

	sys.stdin = std_in
	print(output)
	return f"You are younger than me by {expected_output} year(s)" in output


def task3(module):

	try:
		module.guessing_game()
	except Exception:
		return False
	except KeyboardInterrupt:
		print("Execution of student code cancelled.")
	return True


def task4(module):

	sentence = "Pig latin is a fake language"
	translation = "igpay atinlay siay aay akefay anguagelay" 

	try:
		returned = module.pig_latin(sentence)
	except TypeError:
		print("pig_latin not designed to take an argument as input. Trying with input() instead...")

		returned, output = std_in_out(module.pig_latin, sentence)

		if returned is None:
			print(f"pig_latin does not return the result - it prints: '{output}'")
			return translation in output.lower()

	return translation == returned.lower()


def task5(module):

	sentence = "Pack my box with five dozen liquor jugs"
	returned, output = std_in_out(module.cal_frequency, sentence)
	print("There should be ('i', 3), ('o', 3), ('e', 2), ('u', 2), and all other letters once.")
	print(f"Output: \n '{output}'")

	return input("Did their code work? (y/n)").lower() == 'y'


def task6(module):

	try:
		results = []
		inputs = [[1, 2, 3], [2, 13, 1], [2, 1, 21]]
		answers = [3, 16, 24]
		for (a, b, c), r in zip(inputs, answers):
			returned = module.no_three_sum(a, b, c)
			print(f"{a}, {b}, {c} -> {returned} (answer should be {r})")
			results.append(returned == r)

	except KeyboardInterrupt:
		print("Execution of student code cancelled.")
		return False

	return all(results)


def std_in_out(func, arg):

	std_in = sys.stdin

	with StringIO() as buf, redirect_stdout(buf):

		f = StringIO(arg)
		sys.stdin = f
		returned = func()
		f.close()
		sys.stdin = std_in
		output = buf.getvalue()

	return returned, output

TASKS = task1, task2, task3, task4, task5, task6
