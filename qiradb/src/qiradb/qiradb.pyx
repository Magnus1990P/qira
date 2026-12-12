# cython: language_level=3
# distutils: language = c++
from Trace.Trace cimport Trace

# copied from Trace.h
SIZE_MASK = 0xFF
PAGE_INSTRUCTION = 1
PAGE_READ = 2
PAGE_WRITE = 4

MAXINT = 2**32-1
NO_TID = -1   # Trace.h: any thread


def _tid(tid):
  """A ``tid`` filter argument: None for every thread, else the thread id (u32)."""
  if tid is None:
    return NO_TID
  if not 0 <= tid <= MAXINT:
    raise ValueError("tid out of range: %r" % (tid,))
  return tid

cdef class PyTrace:
  cdef Trace *t

  def __cinit__(self, filename, trace_index, register_size, register_count, is_big_endian):
    if isinstance(filename, str):
      filename = filename.encode('utf-8')
    self.t = new Trace()
    if not self.t.ConnectToFileAndStart(filename, trace_index, register_size, register_count, is_big_endian):
      raise IOError("qiradb: can't open trace %r" % filename)

  def __dealloc__(self):
    del self.t

  def get_maxclnum(self):
    return self.t.GetMaxClnum()

  def get_minclnum(self):
    return self.t.GetMinClnum()

  def did_update(self):
    return self.t.GetDidUpdate()

  def get_pmaps(self):
    ret = {}
    pagemap = self.t.GetPages()
    for address,ttype in pagemap:
      if ttype & PAGE_INSTRUCTION:
        ret[address] = "instruction"
      elif ttype & PAGE_WRITE:
        ret[address] = "memory"
      elif ttype & PAGE_READ:
        ret[address] = "romemory"
    return ret

  def fetch_clnums_by_address_and_type(self, address, ttype, start_clnum, end_clnum, limit, tid=None):
    if isinstance(ttype, (str, bytes)):
      ttype = ord(ttype)
    return self.t.FetchClnumsByAddressAndType(address, ttype, start_clnum, end_clnum, limit, _tid(tid))

  def fetch_registers(self, clnum, tid=None):
    if clnum == -1:   # fetch the latest
      clnum = MAXINT
    return self.t.FetchRegisters(clnum, _tid(tid))

  def fetch_tid(self, clnum):
    """The thread that ran ``clnum`` (from ``<log>_tidmap``), or None for a trace without one."""
    tid = self.t.FetchTid(clnum)
    return None if tid < 0 else tid

  def get_threads(self):
    """The trace's threads in the order they first ran (empty without ``<log>_tidmap``)."""
    return [{"tid": t.tid, "first_clnum": t.first_clnum, "last_clnum": t.last_clnum,
             "instructions": t.instructions, "switches": t.switches}
            for t in self.t.GetThreads()]

  def fetch_memory(self, clnum, address, llen):
    if clnum == -1:   # fetch the latest
      clnum = MAXINT
    return self.t.FetchMemory(clnum, address, llen)

  def fetch_changes_by_clnum(self, clnum, limit, tid=None):
    ret = []
    if limit == -1:
      limit = 0
    its = self.t.FetchChangesByClnum(clnum, limit, _tid(tid))
    for it in its:
      tl = {"address": it.address,
            "data": it.data,
            "clnum": it.clnum,
            "type": chr(self.t.get_type_from_flags(it.flags)),
            "size": it.flags & SIZE_MASK}
      ret.append(tl)
    return ret

