import setuptools

with open("README.md", "r") as fh:

    long_desc = fh.read()


setuptools.setup(
    name='autograde',
    version='0.2',
    scripts=['autograde'],
    author="James Brown",
    author_email="jamesbrown[at]lincoln.ac.uk",
    description="A package for (semi-)automated Blackboard grading",
    long_description=long_desc,
    url="https://github.com/jmbrown89/autograde",
    packages=setuptools.find_packages(),
    py_modules=["rename"],
    install_requires=[
        'click'
    ],
)
