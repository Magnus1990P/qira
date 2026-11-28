# Only the C++ extension lives here; all other metadata is in pyproject.toml.
import os

from Cython.Build import cythonize
from setuptools import Extension, setup

# builds happen in a temporary directory (uv/pip unpack the sdist there); map it away so the
# debug info does not differ between builds and the wheel is reproducible
HERE = os.path.dirname(os.path.abspath(__file__))

qiradb = Extension(
  "qiradb.qiradb",
  sources=["src/qiradb/qiradb.pyx"],
  include_dirs=["src/qiradb/Trace"],
  # Trace.cpp is compiled through qiradb.pyx (`cdef extern from "Trace.cpp"`)
  depends=["src/qiradb/Trace/Trace.cpp", "src/qiradb/Trace/Trace.h"],
  language="c++",
  extra_compile_args=["-std=c++17", "-O2", "-ffile-prefix-map=%s=." % HERE],
)

setup(
  ext_modules=cythonize(
    [qiradb],
    include_path=["src/qiradb"],
    build_dir="build/cython",
    compiler_directives={"language_level": 3},
  ),
)
