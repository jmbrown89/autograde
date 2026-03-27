import setuptools

with open("README.md", "r") as fh:
    long_desc = fh.read()


setuptools.setup(
    name='autograde',
    version='0.3.0',
    author="James Brown",
    description="Tools for processing Blackboard submissions and automated testing",
    long_description=long_desc,
    long_description_content_type="text/markdown",
    url="https://github.com/jmbrown89/autograde",
    packages=setuptools.find_packages(where="src"),
    package_dir={"": "src"},
    python_requires=">=3.6",
    install_requires=[
        'click>=7.0',
        'tqdm>=4.40',
    ],
    entry_points={
        'console_scripts': [
            'autograde=autograde.cli:cli',
        ],
    },
    classifiers=[
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.6",
        "Programming Language :: Python :: 3.7",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
    ],
)
