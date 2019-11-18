# autograde
A code base to assist in the marking of programming assignments submitted to Blackboard.

## Prequisites
- Python 3.5+
- A virtual machine, if you're worried about potentially malicious code!

## Usage
- Download the assignment data from the Grade Centre in Blackboard
  - Download assignments via the "Assignment File Download" menu option. Be sure to click "Show all" to include all students.
  - Download the grade report as a CSV file, via "Work Offline". Ensure you select the relevant column and delimiter type as "comma".
  - Delete rows for students you are not responsible for marking - these will be ignored by autograde.
- Run the script `mark_submission.py` via `python mark_submission.py <zip-file> <csv-file>`
  - `<zip-file>` should be the archive containing all student assignment submissions - do not unzip it first
  - `<csv-file>` should be the grade report, which will be updated by the program as you proceed
 - Follow the instructions for each student submission, providing marks or feedback via the terminal.
 
## How it works
- The bulk zip file is unzipped and the spreadsheet loaded, adding some new columns
- Each assignment is unzipped to a temporary directory, and its content validated
- The code is displayed with syntax highlighting/line numbers for reference and as a security check
- Each task is imported one-by-one and automatically tested, if possible.
- You may be asked to provide input, depending on the student's implementation. 
- Once run, you can give marks and feedback which are saved in the spreadsheet
- The process repeats until all students have been marked

## Caveats
- Marks for your completed assignments are saved in the CSV file as you go along.
- You can Ctrl+C at any time to interrupt marking of a studen (you may need to hit 'Enter' as well)
- If you interrupt/quit before finishing marking an assignment, it will *not* be saved.
- Running the script a second time will give you the option to re-mark, you can skip those if you wish.

## Bugs
- At the moment, student code is imported as whole modules. If the student included a function call within their script
(outside of `if __name__ == '__main__'`) it will be called upon importing. I am looking to rectify this, as it's quite annoying.
- Dependong on the student's implementation, the tests may not always work. Check the code and if in doubt, run it manually.
